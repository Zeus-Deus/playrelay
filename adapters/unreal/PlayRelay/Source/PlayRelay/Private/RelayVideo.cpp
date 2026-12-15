#include "RelayVideo.h"

#include "Async/Async.h"
#include "Dom/JsonObject.h"
#include "Engine/Engine.h"
#include "Engine/GameViewportClient.h"
#include "Engine/World.h"
#include "Framework/Application/SlateApplication.h"
#include "IImageWrapperModule.h"
#include "ImageCore.h"
#include "Misc/Base64.h"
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
    if (Task.IsValid())
        Task.Wait();
}

TSharedPtr<FJsonObject> FVideo::Take()
{
    if (!IsBound())
    {
        UGameViewportClient* Viewport = GEngine ? GEngine->GameViewport : nullptr;
        if (!Viewport || !Viewport->GetWorld() || Viewport->GetWorld()->WorldType != EWorldType::Game ||
            !FSlateApplication::IsInitialized() || !FApp::CanEverRender() || !Viewport->GetWindow())
            return nullptr;
        Window = Viewport->GetWindow();
        Images = &FModuleManager::LoadModuleChecked<IImageWrapperModule>(TEXT("ImageWrapper"));
        Handle = FSlateApplication::Get().GetRenderer()->OnBackBufferReadyToPresent().AddRaw(this, &FVideo::Present);
    }
    FString Jpeg;
    {
        FScopeLock Lock(&Mutex);
        Swap(Jpeg, Latest);
    }
    if (Jpeg.IsEmpty())
        return nullptr;
    auto Frame = MakeShared<FJsonObject>();
    Frame->SetNumberField(TEXT("number"), ++Number);
    Frame->SetStringField(TEXT("jpeg"), MoveTemp(Jpeg));
    return Frame;
}

void FVideo::Present(SWindow& InWindow, ISlateViewportProvider& Viewport)
{
    if (!Window.IsValid() || !Window.HasSameObject(&InWindow))
        return;
    if (Pending)
    {
        if (!Pending->IsReady())
            return;
        Encode();
        Pending.Reset();
    }
    const double Now = FPlatformTime::Seconds();
    if (Now < Next || (Task.IsValid() && !Task.IsReady()))
        return;
    Next = Now + 1.0 / 24.0;
    FRHITexture* Target = Viewport.GetBackBufferResource();
    if (!Target)
        return;
    Extent = Target->GetDesc().Extent;
    Format = Target->GetDesc().Format;
    if (Extent.X < 1 || Extent.Y < 1 || Extent.X > 4096 || Extent.Y > 2160 ||
        (Format != PF_B8G8R8A8 && Format != PF_R8G8B8A8 && Format != PF_A2B10G10R10))
        return;
    Pending = MakeUnique<FRHIGPUTextureReadback>(TEXT("PlayRelay"));
    FRDGBuilder Graph(FRHICommandListImmediate::Get());
    auto Texture = Graph.RegisterExternalTexture(CreateRenderTarget(Target, TEXT("PlayRelayViewport")));
    AddEnqueueCopyPass(Graph, Pending.Get(), Texture);
    Graph.Execute();
}

void FVideo::Encode()
{
    int32 Pitch = 0;
    const auto* Data = static_cast<const uint32*>(Pending->Lock(Pitch));
    if (!Data)
        return;
    TArray<FColor> Pixels;
    if (Pitch >= Extent.X)
    {
        Pixels.SetNumUninitialized(Extent.X * Extent.Y);
        for (int32 Row = 0; Row < Extent.Y; ++Row)
            FMemory::Memcpy(Pixels.GetData() + Row * Extent.X, Data + Row * Pitch, Extent.X * sizeof(FColor));
    }
    Pending->Unlock();
    if (Pixels.IsEmpty())
        return;
    Task = Async(EAsyncExecution::ThreadPool, [this, Size = Extent, Type = Format, Frame = MoveTemp(Pixels)]() mutable
    {
        if (Type == PF_R8G8B8A8)
        {
            for (auto& Pixel : Frame)
                Swap(Pixel.R, Pixel.B);
        }
        else if (Type == PF_A2B10G10R10)
        {
            for (auto& Pixel : Frame)
            {
                const uint32 Raw = Pixel.DWColor();
                Pixel = FColor((Raw >> 2) & 255, (Raw >> 12) & 255, (Raw >> 22) & 255, 255);
            }
        }
        TArray64<uint8> Jpeg;
        if (Images->CompressImage(Jpeg, EImageFormat::JPEG, FImageView(Frame.GetData(), Size.X, Size.Y), 82)
            && Jpeg.Num() < 1500 * 1024)
        {
            FString Payload = FBase64::Encode(Jpeg.GetData(), static_cast<uint32>(Jpeg.Num()));
            FScopeLock Lock(&Mutex);
            Swap(Latest, Payload);
        }
    });
}
}
