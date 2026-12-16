#pragma once

#include "CoreMinimal.h"
#include "Async/Future.h"
#include "HAL/Event.h"
#include "RHIGPUReadback.h"
#include <atomic>

class SWindow;
class ISlateViewportProvider;
class ISocketSubsystem;
class FSocket;
class IImageWrapperModule;
class FJsonObject;

namespace PlayRelay
{
class FVideo final
{
public:
    ~FVideo();
    void Bind(int32 Port, const FString& Token);
    bool IsBound() const { return Handle.IsValid(); }
    TSharedRef<FJsonObject> Report() const;

private:
    struct FFrame
    {
        TArray<FColor> Pixels;
        FIntPoint Size = FIntPoint::ZeroValue;
        EPixelFormat Format = PF_Unknown;
        uint64 Number = 0;
        double Captured = 0;
    };

    void Present(SWindow& InWindow, ISlateViewportProvider& Viewport);
    void Readback();
    void Publish(ISocketSubsystem& Sockets, int32 Port, const FString& Token);
    bool Exchange(FSocket& Socket, const uint8* Data, int32 Count, double Deadline);

    TWeakPtr<SWindow> Window;
    FDelegateHandle Handle;
    IImageWrapperModule* Images = nullptr;
    TUniquePtr<FRHIGPUTextureReadback> Pending;
    FFrame Capture;
    double Next = 0;

    TFuture<void> Worker;
    FEventRef Ready;
    FCriticalSection Mutex;
    FFrame Latest;
    std::atomic<bool> Stopping{false};
    std::atomic<uint64> Presented{0}, Copied{0}, Superseded{0}, Acknowledged{0}, Failures{0};
};
}
