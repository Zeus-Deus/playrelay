#include "RelayVideo.h"

#include "Async/Async.h"
#include "Dom/JsonObject.h"
#include "Engine/Engine.h"
#include "Engine/GameViewportClient.h"
#include "Engine/World.h"
#include "Framework/Application/SlateApplication.h"
#include "IImageWrapperModule.h"
#include "ImageCore.h"
#include "RelayChannel.h"
#include "Sockets.h"
#include "Modules/ModuleManager.h"
#include "RenderGraphBuilder.h"
#include "RenderGraphUtils.h"
#include "Rendering/SlateRenderer.h"
#include "RenderingThread.h"
#include "Slate/SlateViewportProvider.h"

namespace PlayRelay
{
FVideo::~FVideo()
{
    if (IsBound() && FSlateApplication::IsInitialized())
    {
        FSlateApplication::Get().GetRenderer()->OnBackBufferReadyToPresent().Remove(Handle);
        FlushRenderingCommands();
    }
    Stopping = true;
    Ready->Trigger();
    if (Worker.IsValid())
        Worker.Wait();
}

void FVideo::Bind(int32 Port, const FString& Token)
{
    UGameViewportClient* Viewport = GEngine ? GEngine->GameViewport : nullptr;
    if (IsBound() || Token.IsEmpty() || !Viewport || !Viewport->GetWorld() ||
        Viewport->GetWorld()->WorldType != EWorldType::Game || !FSlateApplication::IsInitialized() ||
        !FApp::CanEverRender() || !Viewport->GetWindow() || !FPlatformProcess::SupportsMultithreading())
        return;
    ISocketSubsystem* Sockets = ISocketSubsystem::Get(PLATFORM_SOCKETSUBSYSTEM);
    if (!Sockets)
        return;
    Window = Viewport->GetWindow();
    Images = &FModuleManager::LoadModuleChecked<IImageWrapperModule>(TEXT("ImageWrapper"));
    Worker = Async(EAsyncExecution::Thread, [this, Sockets, Port, Token] { Publish(*Sockets, Port, Token); });
    Handle = FSlateApplication::Get().GetRenderer()->OnBackBufferReadyToPresent().AddRaw(this, &FVideo::Present);
}

TSharedRef<FJsonObject> FVideo::Report() const
{
    auto Out = MakeShared<FJsonObject>();
    Out->SetNumberField(TEXT("presented"), Presented.load());
    Out->SetNumberField(TEXT("copied"), Copied.load());
    Out->SetNumberField(TEXT("superseded"), Superseded.load());
    Out->SetNumberField(TEXT("acknowledged"), Acknowledged.load());
    Out->SetNumberField(TEXT("failures"), Failures.load());
    return Out;
}

void FVideo::Present(SWindow& InWindow, ISlateViewportProvider& Viewport)
{
    if (!Window.IsValid() || !Window.HasSameObject(&InWindow))
        return;
    ++Presented;
    if (Pending)
    {
        if (!Pending->IsReady())
            return;
        Readback();
        Pending.Reset();
    }
    const double Now = FPlatformTime::Seconds();
    if (Now < Next)
        return;
    Next = Now + 1.0 / 24.0;
    FRHITexture* Target = Viewport.GetBackBufferResource();
    if (!Target)
        return;
    const auto Extent = Target->GetDesc().Extent;
    const auto Format = Target->GetDesc().Format;
    if (Extent.X < 1 || Extent.Y < 1 || Extent.X > 4096 || Extent.Y > 2160 ||
        (Format != PF_B8G8R8A8 && Format != PF_R8G8B8A8 && Format != PF_A2B10G10R10))
        return;
    Capture.Size = Extent;
    Capture.Format = Format;
    Capture.Captured = Now;
    Pending = MakeUnique<FRHIGPUTextureReadback>(TEXT("PlayRelay"));
    FRDGBuilder Graph(FRHICommandListImmediate::Get());
    auto Texture = Graph.RegisterExternalTexture(CreateRenderTarget(Target, TEXT("PlayRelayViewport")));
    AddEnqueueCopyPass(Graph, Pending.Get(), Texture);
    Graph.Execute();
}

void FVideo::Readback()
{
    int32 Pitch = 0;
    const auto* Data = static_cast<const uint32*>(Pending->Lock(Pitch));
    if (!Data)
        return;
    const auto Extent = Capture.Size;
    auto& Pixels = Capture.Pixels;
    if (Pitch >= Extent.X)
    {
        Pixels.SetNumUninitialized(Extent.X * Extent.Y);
        for (int32 Row = 0; Row < Extent.Y; ++Row)
            FMemory::Memcpy(Pixels.GetData() + Row * Extent.X, Data + Row * Pitch, Extent.X * sizeof(FColor));
    }
    Pending->Unlock();
    if (Pixels.IsEmpty())
        return;
    Capture.Number = ++Copied;
    {
        FScopeLock Lock(&Mutex);
        if (!Latest.Pixels.IsEmpty())
            ++Superseded;
        Swap(Latest, Capture);
    }
    Capture.Pixels.Reset();
    Ready->Trigger();
}

// One outstanding record. A timeout invalidates the socket, not just its unsent tail.
bool FVideo::Exchange(FSocket& Socket, const uint8* Data, int32 Count, double Deadline)
{
    const auto Poll = FTimespan::FromMilliseconds(10);
    while (!Stopping && FPlatformTime::Seconds() < Deadline)
    {
        if (Count > 0)
        {
            if (!Socket.Wait(ESocketWaitConditions::WaitForWrite, Poll))
                continue;
            int32 Sent = 0;
            if (!Socket.Send(Data, Count, Sent) || Sent <= 0)
                return false;
            Count -= Sent;
            Data += Sent;
        }
        else if (Socket.Wait(ESocketWaitConditions::WaitForRead, Poll))
        {
            uint8 Ack = 0;
            int32 Received = 0;
            return Socket.Recv(&Ack, 1, Received) && Received == 1 && Ack == 1;
        }
    }
    return false;
}

void FVideo::Publish(ISocketSubsystem& Sockets, int32 Port, const FString& Token)
{
    const FString Hello = FString::Printf(TEXT("{\"v\":1,\"op\":\"publish\",\"args\":{},\"token\":\"%s\"}\n"), *Token);
    const FTCHARToUTF8 Bytes(*Hello);
    FUniqueSocket Socket;
    double Retry = 0;
    while (!Stopping)
    {
        Ready->Wait();
        if (Stopping || FPlatformTime::Seconds() < Retry)
            continue;
        if (!Socket)
        {
            Socket = ConnectLoopback(Sockets, Port);
            if (!Socket || !Exchange(*Socket, reinterpret_cast<const uint8*>(Bytes.Get()), Bytes.Length(),
                                     FPlatformTime::Seconds() + 0.75))
            {
                ++Failures;
                Socket.Reset();
                Retry = FPlatformTime::Seconds() + 0.5;
                continue;
            }
        }
        FFrame Frame;
        {
            FScopeLock Lock(&Mutex);
            Swap(Frame, Latest);
        }
        if (Frame.Pixels.IsEmpty() || FPlatformTime::Seconds() - Frame.Captured > 0.5)
            continue;
        if (Frame.Format == PF_R8G8B8A8)
        {
            for (auto& Pixel : Frame.Pixels)
                Swap(Pixel.R, Pixel.B);
        }
        else if (Frame.Format == PF_A2B10G10R10)
        {
            for (auto& Pixel : Frame.Pixels)
            {
                const uint32 Raw = Pixel.DWColor();
                Pixel = FColor((Raw >> 2) & 255, (Raw >> 12) & 255, (Raw >> 22) & 255, 255);
            }
        }
        TArray64<uint8> Jpeg;
        const FImageView Image(Frame.Pixels.GetData(), Frame.Size.X, Frame.Size.Y);
        if (!Images->CompressImage(Jpeg, EImageFormat::JPEG, Image, 82) || Jpeg.Num() > 1500 * 1024)
            continue;
        // Network-order uint64 capture number, uint32 JPEG length, then raw JPEG.
        const uint32 Size = static_cast<uint32>(Jpeg.Num());
        Jpeg.InsertUninitialized(0, 12);
        for (int32 Index = 0; Index < 8; ++Index)
            Jpeg[7 - Index] = static_cast<uint8>(Frame.Number >> (8 * Index));
        for (int32 Index = 0; Index < 4; ++Index)
            Jpeg[11 - Index] = static_cast<uint8>(Size >> (8 * Index));
        if (Exchange(*Socket, Jpeg.GetData(), Size + 12, FPlatformTime::Seconds() + 0.75))
            ++Acknowledged;
        else
        {
            ++Failures;
            Socket.Reset();
            Retry = FPlatformTime::Seconds() + 0.5;
        }
    }
}
}
