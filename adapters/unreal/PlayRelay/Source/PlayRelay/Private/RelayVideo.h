#pragma once

#include "CoreMinimal.h"
#include "Async/Future.h"
#include "HAL/Event.h"
#include "RHIGPUReadback.h"
#include <atomic>

class SWindow;
class ISlateViewportProvider;
class ISocketSubsystem;
class IImageWrapperModule;
class FJsonObject;

#if WITH_DEV_AUTOMATION_TESTS
class FRelayPressureTest;
class FRelayExchangeTest;
#endif

namespace PlayRelay
{
class FVideo final
{
public:
    ~FVideo();
    void SetHuman(bool bActive) { Human = bActive; }
    void Bind(int32 Port, const FString& Token);
    void Pace(float DeltaSeconds); // Game thread, every tick while bound.
    bool IsBound() const { return Handle.IsValid(); }
    TSharedRef<FJsonObject> Report() const;

private:
#if WITH_DEV_AUTOMATION_TESTS
    friend class ::FRelayPressureTest;
    friend class ::FRelayExchangeTest;
#endif
    struct FFrame
    {
        TArray<FColor> Pixels;
        FIntPoint Size = FIntPoint::ZeroValue;
        EPixelFormat Format = PF_Unknown;
        uint64 Number = 0;
        double Captured = 0;
    };

    struct FSlot
    {
        TUniquePtr<FRHIGPUTextureReadback> Copy;
        FIntPoint Size = FIntPoint::ZeroValue;
        EPixelFormat Format = PF_Unknown;
        uint64 Number = 0; // Zero means reusable; otherwise owned by the GPU.
        bool IsReady() const { return Copy->IsReady(); }
        double Captured = 0;
    };

    double Period(FIntPoint Extent, double Now, bool bFull);
    void Present(SWindow& InWindow, ISlateViewportProvider& Viewport);
    void Poll(double Now);
    bool Readback(FSlot& Slot);
    bool Encode(FFrame& Frame, TArray64<uint8>& Jpeg, TFunctionRef<double()> Clock);
    void Publish(ISocketSubsystem& Sockets, int32 Port, const FString& Token);
    template <typename TSocket>
    bool Exchange(TSocket& Socket, TArrayView<uint8> Packet, TFunctionRef<double()> Clock, double Captured = -1);

    TWeakPtr<SWindow> Window;
    FDelegateHandle Handle;
    IImageWrapperModule* Images = nullptr;
    FSlot Slots[4]; // Three normal slots and one lazily allocated stall reserve.
    int32 MaxFPS = 60;
    int32 Pressure = 0;
    double NextChange = 0, LastIncrease = -1;
    bool SlowRead = false;
    uint64 LastRead = 0;
    FFrame Capture;
    double Next = 0;

    TFuture<void> Worker;
    double FallbackUntil = 0;
    FIntPoint FallbackSize = FIntPoint::ZeroValue;
    FEventRef Ready;
    FCriticalSection Mutex;
    FFrame Latest;
    std::atomic<bool> Stopping{false}, WorkerPressure{false}, Human{false};
    std::atomic<int32> Quality{82}, LastQuality{0};
    std::atomic<double> TargetFPS{0}, OldestMs{0}, ReadbackMs{0}, EncodeMs{0}, ExchangeMs{0}, AgeMs{0};
    std::atomic<uint64> Pending{0}, Stalled{0}, Throttled{0}, Unsupported{0}, Reserve{0};
    std::atomic<uint64> ExpiredGPU{0}, CopyErrors{0}, ExpiredQueue{0}, ExpiredEncode{0}, ExpiredSend{0};
    std::atomic<uint64> Encoded{0}, EncodeErrors{0}, Oversize{0}, Fallback{0}, OversizeDrops{0};
    std::atomic<uint64> ConnectErrors{0}, ExchangeErrors{0}, SlowExchanges{0};
    std::atomic<uint64> Submitted{0}, PeakPending{0}, Full{0}, Discarded{0};
    std::atomic<uint64> Presented{0}, Copied{0}, Superseded{0}, Acknowledged{0}, Failures{0};
};
}
