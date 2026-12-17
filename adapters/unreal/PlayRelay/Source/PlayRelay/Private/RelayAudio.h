#pragma once

#include "CoreMinimal.h"
#include "AudioDeviceHandle.h"

class FJsonObject;
class USoundSubmix;

namespace PlayRelay
{
class FRelayMix;

// Game-thread owner. The mixer retains only the sample buffer, never the session.
class FAudio final
{
public:
    explicit FAudio(bool bGameAudio);
    ~FAudio();
    bool IsBound() const { return bSupplied || Device.IsValid(); }
    bool Submit(TConstArrayView<int16> Stereo, int32 Rate);
    FString Read(const FJsonObject& Args, FJsonObject& Out);

private:
    const bool bSupplied;
    TSharedRef<FRelayMix, ESPMode::ThreadSafe> Mix;
    FAudioDeviceHandle Device;
    TWeakObjectPtr<USoundSubmix> Submix;
    uint64 Frame = 0;
    int32 Reads = 0;
};
}
