#pragma once

#include "PlayRelay.h"

namespace PlayRelay
{
struct FSnapshot
{
    TFunction<TUniquePtr<ISimulation>()> Fork;
    TFunction<void()> Restore;

    template <class TValueWorld>
    static FSnapshot Capture(TValueWorld& Live)
    {
        const auto Copy = MakeShared<const TValueWorld>(Live);
        return {
            [Copy]() -> TUniquePtr<ISimulation> { return MakeUnique<TValueWorld>(*Copy); },
            [Copy, &Live]() { Live = *Copy; }
        };
    }
};

/** Optional capability for isolated, deterministic worlds. Never capture live engine objects. */
class ISimulation : public IWorld
{
public:
    virtual ISimulation* Simulation() final { return this; }
    virtual FSnapshot Save() = 0;
    virtual bool Idle() const = 0;
    virtual uint64 Digest() const = 0;
    virtual bool Configure(const TMap<FString, int32>& Changes) = 0;
};
}
