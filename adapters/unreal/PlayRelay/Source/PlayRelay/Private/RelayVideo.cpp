#include "RelayVideo.h"

#include "Async/Async.h"
#include "Dom/JsonObject.h"
#include "Engine/Engine.h"
#include "Engine/GameViewportClient.h"
#include "Engine/World.h"
#include "Framework/Application/SlateApplication.h"
#include "IImageWrapperModule.h"
#include "ImageCore.h"
#include "Misc/ScopeTryLock.h"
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
    Stopping = true;
    Ready->Trigger();
    if (IsBound())
    {
        if (FSlateApplication::IsInitialized())
            FSlateApplication::Get().GetRenderer()->OnBackBufferReadyToPresent().Remove(Handle);
        FlushRenderingCommands();
    }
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
    Out->SetNumberField(TEXT("submitted"), Submitted.load());
    Out->SetNumberField(TEXT("peak_pending"), PeakPending.load());
    Out->SetNumberField(TEXT("full"), Full.load());
    Out->SetNumberField(TEXT("discarded"), Discarded.load());
    Out->SetNumberField(TEXT("copied"), Copied.load());
    Out->SetNumberField(TEXT("superseded"), Superseded.load());
    Out->SetNumberField(TEXT("acknowledged"), Acknowledged.load());
    Out->SetNumberField(TEXT("failures"), Failures.load());
    return Out;
}

void FVideo::Present(SWindow& InWindow, ISlateViewportProvider& Viewport)
{
    if (Stopping || !Window.IsValid() || !Window.HasSameObject(&InWindow))
        return;
    ++Presented;
    const double Now = FPlatformTime::Seconds();
    Poll(Now);
    if (Now < Next)
        return;
    FRHITexture* Target = Viewport.GetBackBufferResource();
    if (!Target || Target->IsMultisampled())
        return;
    const auto Extent = Target->GetDesc().Extent;
    const auto Format = Target->GetDesc().Format;
    if (Extent.X < 1 || Extent.Y < 1 || Extent.X > 4096 || Extent.Y > 2160 ||
        (Format != PF_B8G8R8A8 && Format != PF_R8G8B8A8 && Format != PF_A2B10G10R10))
        return;

    // At most 60 Hz and about 1080p30 worth of pixels. Carry fractional
    // deadlines across presentations but never accumulate a catch-up burst.
    const double Period = FMath::Max(1.0 / 60.0, Extent.X * Extent.Y / (1920.0 * 1080.0 * 30.0));
    Next = FMath::Max(Now + Period * 0.5, Next + Period);
    FSlot* Free = nullptr;
    uint64 Pending = 0;
    for (auto& Slot : Slots)
    {
        if (Slot.Number)
            ++Pending;
        else if (!Free)
            Free = &Slot;
    }
    if (!Free)
    {
        ++Full;
        return;
    }
    // The RHI assumes a reused staging texture still has its original layout.
    if (!Free->Copy || Free->Size != Extent || Free->Format != Format)
        Free->Copy = MakeUnique<FRHIGPUTextureReadback>(TEXT("PlayRelay"));
    Free->Size = Extent;
    Free->Format = Format;
    Free->Captured = Now;
    Free->Number = ++Submitted;
    PeakPending = FMath::Max(PeakPending.load(), Pending + 1);
    FRDGBuilder Graph(FRHICommandListImmediate::Get());
    auto Texture = Graph.RegisterExternalTexture(CreateRenderTarget(Target, TEXT("PlayRelayViewport")));
    AddEnqueueCopyPass(Graph, Free->Copy.Get(), Texture);
    Graph.Execute();
}

// A slow fence cannot block a newer copy. Retire every signalled slot but
// transfer at most one frame to the CPU, and never go backwards on the wire.
template <typename TSlot, size_t N>
static TSlot* SelectReady(TSlot (&Slots)[N], uint64& LastRead, double Now, uint64& Dropped)
{
    TSlot* Newest = nullptr;
    for (auto& Slot : Slots)
    {
        if (!Slot.Number || !Slot.IsReady())
            continue;
        if (Slot.Number <= LastRead || Now - Slot.Captured > 0.25)
        {
            ++Dropped;
            Slot.Number = 0;
            continue;
        }
        if (Newest)
        {
            ++Dropped;
            Newest->Number = 0;
        }
        LastRead = Slot.Number;
        Newest = &Slot;
    }
    return Newest;
}

void FVideo::Poll(double Now)
{
    uint64 Dropped = 0;
    if (FSlot* Newest = SelectReady(Slots, LastRead, Now, Dropped))
    {
        if (!Readback(*Newest))
            ++Dropped;
        Newest->Number = 0;
    }
    Discarded += Dropped;
}

bool FVideo::Readback(FSlot& Slot)
{
    int32 Pitch = 0, Height = 0;
    const auto* Data = static_cast<const uint32*>(Slot.Copy->Lock(Pitch, &Height));
    if (!Data)
        return false;
    const FIntPoint Extent = Slot.Size;
    if (Pitch < Extent.X || Height < Extent.Y)
    {
        Slot.Copy->Unlock();
        return false;
    }
    Capture.Size = Extent;
    Capture.Format = Slot.Format;
    Capture.Captured = Slot.Captured;
    Capture.Number = Slot.Number;
    Capture.Pixels.SetNumUninitialized(Extent.X * Extent.Y, EAllowShrinking::No);
    for (int32 Row = 0; Row < Extent.Y; ++Row)
        FMemory::Memcpy(Capture.Pixels.GetData() + Row * Extent.X,
                        Data + int64(Row) * Pitch, Extent.X * sizeof(FColor));
    Slot.Copy->Unlock();
    {
        FScopeTryLock Lock(&Mutex);
        if (!Lock.IsLocked())
            return false;
        if (!Latest.Pixels.IsEmpty())
            ++Superseded;
        Swap(Latest, Capture);
    }
    ++Copied;
    Capture.Pixels.Reset();
    Ready->Trigger();
    return true;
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
        if (Frame.Pixels.IsEmpty() || FPlatformTime::Seconds() - Frame.Captured > 0.25)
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
        if (!Images->CompressImage(Jpeg, EImageFormat::JPEG, Image, 82) || Jpeg.Num() > 1500 * 1024 ||
            FPlatformTime::Seconds() - Frame.Captured > 0.25)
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

#if WITH_DEV_AUTOMATION_TESTS
#include "Misc/AutomationTest.h"

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FRelayVideoTest, "PlayRelay.Media.Readbacks",
    EAutomationTestFlags::ClientContext | EAutomationTestFlags::EngineFilter)

bool FRelayVideoTest::RunTest(const FString&)
{
    struct FTestSlot
    {
        uint64 Number;
        double Captured;
        bool bReady;
        bool IsReady() const { return bReady; }
    };
    FTestSlot Slots[] = {{1, 0.9, false}, {2, 0.95, true}, {3, 0.99, true}};
    uint64 Last = 0, Dropped = 0;
    TestTrue(TEXT("Newest signalled copy"), PlayRelay::SelectReady(Slots, Last, 1.0, Dropped) == &Slots[2]);
    TestTrue(TEXT("No overwrite while pending"), Slots[0].Number == 1 && Slots[1].Number == 0 && Last == 3);
    Slots[2].Number = 0;
    Slots[0].bReady = true;
    TestNull(TEXT("Late fence cannot regress"), PlayRelay::SelectReady(Slots, Last, 1.01, Dropped));
    Slots[1] = {4, 1.02, true};
    TestNull(TEXT("Expired copy"), PlayRelay::SelectReady(Slots, Last, 2.0, Dropped));
    TestTrue(TEXT("Slots reclaimed"), !Slots[0].Number && !Slots[1].Number && Dropped == 3);
    return true;
}
#endif
