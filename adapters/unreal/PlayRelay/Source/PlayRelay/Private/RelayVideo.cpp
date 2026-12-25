#include "RelayVideo.h"

#include "Async/Async.h"
#include "Dom/JsonObject.h"
#include "Engine/Engine.h"
#include "Engine/GameViewportClient.h"
#include "Engine/World.h"
#include "Framework/Application/SlateApplication.h"
#include "HAL/IConsoleManager.h"
#include "IImageWrapperModule.h"
#include "ImageCore.h"
#include "Misc/CommandLine.h"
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
// Leave room for delivery and broker residency within the 1500 ms viewer budget.
static constexpr double CaptureLifetime = 0.9;
static constexpr int32 MaxJpegBytes = 1500 * 1024;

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
    int32 Requested = 0;
    if (FParse::Value(FCommandLine::Get(), TEXT("PlayRelayCaptureFPS="), Requested) && Requested > 0)
        MaxFPS = FMath::Min(Requested, 60);
    Window = Viewport->GetWindow();
    Images = &FModuleManager::LoadModuleChecked<IImageWrapperModule>(TEXT("ImageWrapper"));
    Worker = Async(EAsyncExecution::Thread, [this, Sockets, Port, Token] { Publish(*Sockets, Port, Token); });
    Handle = FSlateApplication::Get().GetRenderer()->OnBackBufferReadyToPresent().AddRaw(this, &FVideo::Present);
}

void FVideo::Pace(float DeltaSeconds)
{
    // Without a display nothing slows an unlimited game down. Hundreds of frames a second starve the
    // picture's own GPU copies until it freezes. Applying game settings can clear the limit again.
    if (!FSlateApplication::Get().IsRenderingOffScreen() || GEngine->bUseFixedFrameRate ||
        GEngine->GetMaxTickRate(DeltaSeconds) > 0)
        return;
    static IConsoleVariable* Limit = IConsoleManager::Get().FindConsoleVariable(TEXT("t.MaxFPS"));
    // "Unlimited" set in a config file, on the command line or in the console is a choice.
    if (Limit && (Limit->GetFlags() & ECVF_SetByMask) <= ECVF_SetByScalability)
        Limit->Set(60.0f, ECVF_SetByScalability);
}

TSharedRef<FJsonObject> FVideo::Report() const
{
    auto Out = MakeShared<FJsonObject>();
    Out->SetNumberField(TEXT("presented"), Presented.load());
    Out->SetNumberField(TEXT("throttled"), Throttled.load());
    Out->SetNumberField(TEXT("unsupported"), Unsupported.load());
    Out->SetNumberField(TEXT("submitted"), Submitted.load());
    Out->SetNumberField(TEXT("pending"), Pending.load());
    Out->SetNumberField(TEXT("peak_pending"), PeakPending.load());
    Out->SetNumberField(TEXT("stalled"), Stalled.load());
    Out->SetNumberField(TEXT("oldest_pending_ms"), OldestMs.load());
    Out->SetNumberField(TEXT("full"), Full.load());
    Out->SetNumberField(TEXT("reserve"), Reserve.load());
    Out->SetNumberField(TEXT("discarded"), Discarded.load());
    Out->SetNumberField(TEXT("expired_gpu"), ExpiredGPU.load());
    Out->SetNumberField(TEXT("copy_errors"), CopyErrors.load());
    Out->SetNumberField(TEXT("copied"), Copied.load());
    Out->SetNumberField(TEXT("readback_ms"), ReadbackMs.load());
    Out->SetNumberField(TEXT("superseded"), Superseded.load());
    Out->SetNumberField(TEXT("expired_queue"), ExpiredQueue.load());
    Out->SetNumberField(TEXT("expired_encode"), ExpiredEncode.load());
    Out->SetNumberField(TEXT("expired_send"), ExpiredSend.load());
    Out->SetNumberField(TEXT("oversize"), Oversize.load());
    Out->SetNumberField(TEXT("oversize_drops"), OversizeDrops.load());
    Out->SetNumberField(TEXT("fallback"), Fallback.load());
    Out->SetNumberField(TEXT("encode_errors"), EncodeErrors.load());
    Out->SetNumberField(TEXT("encoded"), Encoded.load());
    Out->SetNumberField(TEXT("encode_ms"), EncodeMs.load());
    Out->SetNumberField(TEXT("capture_age_ms"), AgeMs.load());
    Out->SetNumberField(TEXT("slow_exchanges"), SlowExchanges.load());
    Out->SetNumberField(TEXT("exchange_ms"), ExchangeMs.load());
    Out->SetNumberField(TEXT("acknowledged"), Acknowledged.load());
    Out->SetNumberField(TEXT("connect_errors"), ConnectErrors.load());
    Out->SetNumberField(TEXT("exchange_errors"), ExchangeErrors.load());
    Out->SetNumberField(TEXT("failures"), Failures.load());
    Out->SetNumberField(TEXT("target_fps"), TargetFPS.load());
    Out->SetNumberField(TEXT("target_quality"), Quality.load());
    Out->SetNumberField(TEXT("quality"), LastQuality.load());
    return Out;
}

// Only the render thread schedules copies. A late fence is never recycled;
// if all normal slots stall, try one independent readback, not a growing pool.
template <typename TSlot, size_t N>
static TSlot* SelectFree(TSlot (&Slots)[N], double Now)
{
    bool AllStalled = true;
    for (size_t I = 0; I + 1 < N; ++I)
    {
        if (!Slots[I].Number)
            return &Slots[I];
        AllStalled &= Now - Slots[I].Captured >= CaptureLifetime;
    }
    return AllStalled && !Slots[N - 1].Number ? &Slots[N - 1] : nullptr;
}

double FVideo::Period(FIntPoint Extent, double Now, bool bFull)
{
    const bool Busy = WorkerPressure.exchange(false) || bFull || SlowRead;
    SlowRead = false;
    if (Busy)
    {
        if (Now >= LastIncrease + 0.4)
        {
            LastIncrease = Now;
            Pressure = FMath::Min(Pressure + 1, 3);
        }
        NextChange = Now + 1.5;
    }
    else if (Pressure && Now >= NextChange)
    {
        --Pressure;
        NextChange = Now + 1.5;
    }
    Quality = 82 - Pressure * 10;
    const double Budget = FMath::Min(double(MaxFPS), (1920.0 * 1080.0 * 30.0) / (Extent.X * Extent.Y));
    const double Divisor = 1.0 + Pressure * (Human ? 0.5 : 1.0);
    const double Rate = FMath::Min(Budget, FMath::Max(3.0, Budget / Divisor));
    TargetFPS = Rate;
    return 1.0 / Rate;
}

void FVideo::Present(SWindow& InWindow, ISlateViewportProvider& Viewport)
{
    if (Stopping || !Window.IsValid() || !Window.HasSameObject(&InWindow))
        return;
    ++Presented;
    const double Now = FPlatformTime::Seconds();
    Poll(Now);
    if (Now < Next)
    {
        ++Throttled;
        return;
    }
    FRHITexture* Target = Viewport.GetBackBufferResource();
    if (!Target || Target->IsMultisampled())
    {
        ++Unsupported;
        return;
    }
    const auto Extent = Target->GetDesc().Extent;
    const auto Format = Target->GetDesc().Format;
    if (Extent.X < 1 || Extent.Y < 1 || Extent.X > 4096 || Extent.Y > 2160 ||
        (Format != PF_B8G8R8A8 && Format != PF_R8G8B8A8 && Format != PF_A2B10G10R10))
    {
        ++Unsupported;
        return;
    }

    FSlot* Free = SelectFree(Slots, Now);
    const double Interval = Period(Extent, Now, !Free);
    // Carry fractional deadlines, never a backlog of missed captures.
    Next = FMath::Max(Now + Interval * 0.5, Next + Interval);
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
    if (Free == &Slots[UE_ARRAY_COUNT(Slots) - 1])
        ++Reserve;
    PeakPending = FMath::Max(PeakPending.load(), ++Pending);
    FRDGBuilder Graph(FRHICommandListImmediate::Get());
    auto Texture = Graph.RegisterExternalTexture(CreateRenderTarget(Target, TEXT("PlayRelayViewport")));
    AddEnqueueCopyPass(Graph, Free->Copy.Get(), Texture);
    Graph.Execute();
}

// A slow fence cannot block a newer copy. Retire every signalled slot but
// transfer at most one frame to the CPU, and never go backwards on the wire.
template <typename TSlot, size_t N>
static TSlot* SelectReady(TSlot (&Slots)[N], uint64& LastRead, double Now, uint64& Dropped,
                          uint64* Expired = nullptr)
{
    TSlot* Newest = nullptr;
    for (auto& Slot : Slots)
    {
        if (!Slot.Number || !Slot.IsReady())
            continue;
        const bool TooOld = Now - Slot.Captured >= CaptureLifetime;
        if (Slot.Number <= LastRead || TooOld)
        {
            if (Expired && TooOld)
                ++*Expired;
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
    uint64 Dropped = 0, Expired = 0;
    if (FSlot* Newest = SelectReady(Slots, LastRead, Now, Dropped, &Expired))
    {
        const double Delay = Now - Newest->Captured;
        SlowRead |= Delay >= 0.15;
        ReadbackMs = Delay * 1000;
        if (!Readback(*Newest))
        {
            ++CopyErrors;
            ++Dropped;
        }
        Newest->Number = 0;
    }
    if (Expired)
    {
        ExpiredGPU += Expired;
        SlowRead = true;
    }
    Discarded += Dropped;
    uint64 InFlight = 0, Late = 0;
    double Oldest = 0;
    for (const auto& Slot : Slots)
    {
        if (!Slot.Number)
            continue;
        ++InFlight;
        Oldest = FMath::Max(Oldest, Now - Slot.Captured);
        Late += Now - Slot.Captured >= CaptureLifetime;
    }
    Pending = InFlight;
    Stalled = Late;
    OldestMs = Oldest * 1000;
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

static void WriteU32(uint8* Data, uint32 Number)
{
    for (int32 Index = 0; Index < 4; ++Index)
        Data[3 - Index] = static_cast<uint8>(Number >> (8 * Index));
}

// One outstanding record. A timeout invalidates the socket, not just its unsent tail.
template <typename TSocket>
bool FVideo::Exchange(TSocket& Socket, TArrayView<uint8> Packet, TFunctionRef<double()> Clock, double Captured)
{
    const double Start = Clock();
    const double Deadline = Captured < 0 ? Start + 0.75 : FMath::Min(Start + 0.75, Captured + 1.5);
    const uint8* Data = Packet.GetData();
    int32 Count = Packet.Num();
    bool Ok = false;
    const auto Poll = FTimespan::FromMilliseconds(10);
    while (!Stopping && Clock() < Deadline)
    {
        if (Count > 0)
        {
            if (!Socket.Wait(ESocketWaitConditions::WaitForWrite, Poll))
                continue;
            const double Now = Clock();
            if (Now >= Deadline)
                break;
            // Restamp only before the very first write. After a partial send,
            // the entire record is immutable, even the unsent header suffix.
            if (Captured >= 0 && Data == Packet.GetData())
            {
                if (Now - Captured >= CaptureLifetime)
                {
                    ++ExpiredSend;
                    break;
                }
                const uint32 Age = static_cast<uint32>((Now - Captured) * 1000);
                WriteU32(Packet.GetData() + 12, Age);
                AgeMs = Age;
            }
            int32 Sent = 0;
            if (!Socket.Send(Data, Count, Sent) || Sent <= 0)
                break;
            Count -= Sent;
            Data += Sent;
        }
        else if (Socket.Wait(ESocketWaitConditions::WaitForRead, Poll))
        {
            uint8 Ack = 0;
            int32 Received = 0;
            Ok = Socket.Recv(&Ack, 1, Received) && Received == 1 && Ack == 1 && Clock() < Deadline;
            break;
        }
    }
    if (Captured >= 0)
    {
        const double Duration = Clock() - Start;
        ExchangeMs = Duration * 1000;
        if (Duration >= 0.05)
        {
            ++SlowExchanges;
            WorkerPressure = true;
        }
    }
    return Ok;
}

bool FVideo::Encode(FFrame& Frame, TArray64<uint8>& Jpeg, TFunctionRef<double()> Clock)
{
    if (Frame.Pixels.IsEmpty())
        return false;
    const double Start = Clock();
    if (Start - Frame.Captured >= CaptureLifetime)
    {
        ++ExpiredQueue;
        WorkerPressure = true;
        return false;
    }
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
    const FImageView Image(Frame.Pixels.GetData(), Frame.Size.X, Frame.Size.Y);
    // Keep an oversized viewport on the cheaper path for five seconds rather
    // than paying for a full failed encode on every frame. Retry at most once.
    bool Reduced = Frame.Size == FallbackSize && Start < FallbackUntil;
    for (;;)
    {
        FImage Small;
        FImageView Source = Image;
        if (Reduced && Frame.Pixels.Num() > 1920 * 1080)
        {
            FImageCore::ResizeImageAllocDest(Image, Small, Frame.Size.X / 2, Frame.Size.Y / 2,
                                             FImageCore::EResizeImageFilter::Box);
            Source = Small;
        }
        const int32 Q = Reduced ? 45 : Quality.load();
        if (!Images->CompressImage(Jpeg, EImageFormat::JPEG, Source, Q) || Jpeg.IsEmpty())
        {
            ++EncodeErrors;
            return false;
        }
        if (Jpeg.Num() <= MaxJpegBytes)
        {
            LastQuality = Q;
            if (Reduced)
                ++Fallback;
            break;
        }
        ++Oversize;
        WorkerPressure = true;
        FallbackUntil = Start + 5.0;
        FallbackSize = Frame.Size;
        if (Reduced || Stopping || Clock() - Frame.Captured >= CaptureLifetime)
        {
            ++OversizeDrops;
            return false;
        }
        Reduced = true;
    }

    // jpeg-v2: network-order capture number, JPEG length, age at send (ms).
    const uint32 Size = static_cast<uint32>(Jpeg.Num());
    Jpeg.InsertUninitialized(0, 16);
    const double End = Clock();
    EncodeMs = (End - Start) * 1000;
    if (End - Start >= 0.05)
        WorkerPressure = true;
    if (End - Frame.Captured >= CaptureLifetime)
    {
        ++ExpiredEncode;
        return false;
    }
    const uint32 Age = static_cast<uint32>((End - Frame.Captured) * 1000);
    for (int32 Index = 0; Index < 8; ++Index)
        Jpeg[7 - Index] = static_cast<uint8>(Frame.Number >> (8 * Index));
    WriteU32(Jpeg.GetData() + 8, Size);
    WriteU32(Jpeg.GetData() + 12, Age);
    ++Encoded;
    return true;
}

void FVideo::Publish(ISocketSubsystem& Sockets, int32 Port, const FString& Token)
{
    const FString Hello = FString::Printf(TEXT("{\"v\":1,\"op\":\"publish\",\"args\":{},\"token\":\"%s\"}\n"), *Token);
    const FTCHARToUTF8 Bytes(*Hello);
    TArray<uint8> Greeting(reinterpret_cast<const uint8*>(Bytes.Get()), Bytes.Length());
    auto Clock = [] { return FPlatformTime::Seconds(); };
    FUniqueSocket Socket;
    double Retry = 0, LastAck = 0;
    FFrame Frame;
    while (!Stopping)
    {
        Ready->Wait();
        if (Stopping || FPlatformTime::Seconds() < Retry)
            continue;
        // The broker closes idle producers. Don't lose every other low-rate
        // frame to a write on a connection that has already timed out.
        if (Socket && FPlatformTime::Seconds() - LastAck >= 1.0)
            Socket.Reset();
        if (!Socket)
        {
            Socket = ConnectLoopback(Sockets, Port);
            if (!Socket || !Exchange(*Socket, Greeting, Clock))
            {
                WorkerPressure = true;
                ++ConnectErrors;
                ++Failures;
                Socket.Reset();
                Retry = FPlatformTime::Seconds() + 0.5;
                continue;
            }
            LastAck = FPlatformTime::Seconds();
        }
        Frame.Pixels.Reset();
        {
            FScopeLock Lock(&Mutex);
            Swap(Frame, Latest);
        }
        TArray64<uint8> Jpeg;
        if (!Encode(Frame, Jpeg, Clock))
            continue;
        if (Exchange(*Socket, MakeArrayView(Jpeg.GetData(), int32(Jpeg.Num())), Clock, Frame.Captured))
        {
            LastAck = Clock();
            ++Acknowledged;
        }
        else
        {
            WorkerPressure = true;
            ++ExchangeErrors;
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

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FRelayPressureTest, "PlayRelay.Media.Pressure",
    EAutomationTestFlags::ClientContext | EAutomationTestFlags::EngineFilter)

bool FRelayPressureTest::RunTest(const FString&)
{
    using namespace PlayRelay;
    struct FProbe
    {
        uint64 Number;
        double Captured;
        bool bReady;
        bool IsReady() const { return bReady; }
    };
    FProbe Slots[] = {{1, 0, false}, {2, 0.1, false}, {3, 0.2, false}, {}};
    uint64 Last = 0, Dropped = 0;
    TestNull(TEXT("No extra copy during ordinary pressure"), SelectFree(Slots, 0.3));
    TestNull(TEXT("Timeout is not a GPU fence"), SelectReady(Slots, Last, 2.0, Dropped));
    TestTrue(TEXT("Use a bounded spare when all normal slots stall"), SelectFree(Slots, 2.0) == &Slots[3]);
    Slots[3] = {4, 2.0, false};
    TestNull(TEXT("No allocation or reuse when every fence stalls"), SelectFree(Slots, 4.0));
    TestTrue(TEXT("GPU still owns all slots"), Slots[0].Number == 1 && Slots[1].Number == 2 &&
             Slots[2].Number == 3 && Slots[3].Number == 4);
    Slots[0].bReady = true;
    TestNull(TEXT("Expired fence releases without a read"), SelectReady(Slots, Last, 4.0, Dropped));
    TestTrue(TEXT("Recover on signal"), SelectFree(Slots, 4.0) == &Slots[0]);
    Slots[0] = {5, 4.0, true};
    TestTrue(TEXT("375 ms GPU copy still usable"), SelectReady(Slots, Last, 4.375, Dropped) == &Slots[0]);

    FVideo Video;
    Video.Images = &FModuleManager::LoadModuleChecked<IImageWrapperModule>(TEXT("ImageWrapper"));
    FVideo::FFrame Frame;
    Frame.Number = 0x01020304050607ULL;
    Frame.Captured = 4.0;
    Frame.Format = PF_B8G8R8A8;
    Frame.Size = {16, 16};
    Frame.Pixels.Init(FColor::Red, 256);
    TArray64<uint8> Packet;
    TestTrue(TEXT("375 ms at dequeue does not starve publication"),
             Video.Encode(Frame, Packet, [] { return 4.375; }));
    int32 Calls = 0;
    TestTrue(TEXT("Slow encode still publishes"), Video.Encode(Frame, Packet, [&Calls] {
        return Calls++ == 0 ? 4.125 : 4.5;
    }));
    const uint8 Prefix[] = {0, 1, 2, 3, 4, 5, 6, 7};
    if (TestTrue(TEXT("Record with payload"), Packet.Num() > 16))
    {
        TestTrue(TEXT("Network-order capture ID"), !FMemory::Memcmp(Packet.GetData(), Prefix, 8));
        TestTrue(TEXT("Network-order byte count"), Packet[8] == 0 && Packet[9] == 0 &&
                 Packet[10] * 256 + Packet[11] == Packet.Num() - 16);
        TestTrue(TEXT("Capture age includes encode, ms"), Packet[12] == 0 && Packet[13] == 0 &&
                 Packet[14] == 1 && Packet[15] == 244);
    }
    Calls = 0;
    TestFalse(TEXT("Expiry during encode"), Video.Encode(Frame, Packet, [&Calls] {
        return Calls++ == 0 ? 4.125 : 5.5;
    }));
    TestFalse(TEXT("Expired before encode"), Video.Encode(Frame, Packet, [] { return 5.5; }));

    Frame.Size = {3840, 2160};
    Frame.Pixels.SetNumUninitialized(Frame.Size.X * Frame.Size.Y);
    FRandomStream Noise(42);
    for (auto& Pixel : Frame.Pixels)
        Pixel.DWColor() = Noise.GetUnsignedInt();
    const bool bEncoded = Video.Encode(Frame, Packet, [] { return 4.125; });
    if (TestTrue(TEXT("Oversized 4K noise recovers within broker limit"),
                 bEncoded && Packet.Num() > 16 && Packet.Num() <= 16 + 1500 * 1024))
    {
        FImage Decoded;
        TestTrue(TEXT("Decodable fallback JPEG"), Video.Images->DecompressImage(
                 Packet.GetData() + 16, Packet.Num() - 16, Decoded) && Decoded.SizeX > 0);
    }
    const auto Stats = Video.Report();
    double Count = 0;
    TestTrue(TEXT("Oversize counted"), Stats->TryGetNumberField(TEXT("oversize"), Count) && Count >= 1);
    TestTrue(TEXT("Late encode counted"), Stats->TryGetNumberField(TEXT("expired_encode"), Count) && Count == 1);
    TestTrue(TEXT("Stale dequeue counted"), Stats->TryGetNumberField(TEXT("expired_queue"), Count) && Count == 1);

    FVideo Cadence;
    const FIntPoint HD(1280, 720);
    const double Normal = Cadence.Period(HD, 1.0, false);
    const double Busy = Cadence.Period(HD, 1.5, true);
    TestTrue(TEXT("GPU pressure lowers rate and quality"), Busy > Normal && Cadence.Quality < 82);
    Cadence.WorkerPressure = true;
    const double Slow = Cadence.Period(HD, 2.0, false);
    TestTrue(TEXT("Socket pressure also backs off"), Slow > Busy);
    Cadence.SetHuman(true);
    TestTrue(TEXT("Prioritize human cadence under pressure"), Cadence.Period(HD, 2.1, false) < Slow);
    Cadence.SetHuman(false);
    TestTrue(TEXT("No immediate oscillation"), Cadence.Period(HD, 2.2, false) == Slow);
    for (int32 I = 1; I <= 12; ++I)
        Cadence.Period(HD, 2.2 + I, false);
    TestTrue(TEXT("Healthy recovery"), Cadence.Period(HD, 15, false) == Normal && Cadence.Quality == 82);
    Cadence.MaxFPS = 12;
    TestTrue(TEXT("Respect explicit cap"), Cadence.Period(HD, 16, false) >= 1.0 / 12);
    TestTrue(TEXT("Retain pixel budget"), Cadence.Period({3840, 2160}, 17, false) >= 1.0 / 7.5);
    return true;
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FRelayExchangeTest, "PlayRelay.Media.Exchange",
    EAutomationTestFlags::ClientContext | EAutomationTestFlags::EngineFilter)

bool FRelayExchangeTest::RunTest(const FString&)
{
    struct FStream
    {
        double Time = 4.125;
        TArray<uint8> Received;
        bool Wait(ESocketWaitConditions::Type, FTimespan)
        {
            Time += 0.125;
            return true;
        }
        bool Send(const uint8* Data, int32 Count, int32& Sent)
        {
            Sent = FMath::Min(Count, 7);
            Received.Append(Data, Sent);
            return true;
        }
        bool Recv(uint8* Ack, int32, int32& Count)
        {
            *Ack = 1;
            Count = 1;
            return true;
        }
    } Stream;
    auto Clock = [&Stream] { return Stream.Time; };
    PlayRelay::FVideo Video;
    uint8 Record[] = {0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 4, 0, 0, 0, 125, 255, 216, 255, 217};
    TestTrue(TEXT("Slow, split record acknowledged"), Video.Exchange(Stream, Record, Clock, 4.0));
    if (TestEqual(TEXT("Exact wire length"), Stream.Received.Num(), int32(sizeof(Record))))
    {
        TestTrue(TEXT("Age includes initial write wait, not subsequent short writes"),
                 Stream.Received[14] == 0 && Stream.Received[15] == 250);
        TestTrue(TEXT("Partial sends preserve payload"), !FMemory::Memcmp(Stream.Received.GetData() + 16, Record + 16, 4));
    }
    TestTrue(TEXT("A slow ACK reports pressure"), Video.WorkerPressure && Video.SlowExchanges == 1);
    Stream.Received.Reset();
    Stream.Time = 4.875;
    TestFalse(TEXT("Expired while waiting for writable"), Video.Exchange(Stream, Record, Clock, 4.0));
    TestTrue(TEXT("Don't start an expired record"), Stream.Received.IsEmpty());
    return true;
}
#endif
