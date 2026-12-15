#pragma once

#include "CoreMinimal.h"
#include "Async/Future.h"
#include "RHIGPUReadback.h"

class SWindow;
class ISlateViewportProvider;
class IImageWrapperModule;
class FJsonObject;

namespace PlayRelay
{
class FVideo final
{
public:
    ~FVideo();
    TSharedPtr<FJsonObject> Take();
    bool IsBound() const { return Handle.IsValid(); }

private:
    void Present(SWindow& InWindow, ISlateViewportProvider& Viewport);
    void Encode();

    TWeakPtr<SWindow> Window;
    FDelegateHandle Handle;
    IImageWrapperModule* Images = nullptr;
    TUniquePtr<FRHIGPUTextureReadback> Pending;
    FIntPoint Extent;
    EPixelFormat Format = PF_Unknown;
    double Next = 0;
    TFuture<void> Task;
    FCriticalSection Mutex;
    FString Latest;
    int64 Number = 0;
};
}
