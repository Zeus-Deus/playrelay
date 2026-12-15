#pragma once

#if WITH_PLAYRELAY
#include "GardenState.h"
#include "PlayRelaySimulation.h"

class FGardenBinding final : public PlayRelay::ISimulation
{
public:
    explicit FGardenBinding(uint32 Seed) : State(Seed) {}
    FGardenState State;
    void Register(PlayRelay::FSession& Session);
    virtual PlayRelay::FObject Observe() const override;
    virtual PlayRelay::FObject Inspect() const override;
    virtual PlayRelay::FEvent Step(uint8 Buttons) override;
    virtual PlayRelay::FEvent Act(const FString& Name, const FString& Target) override;
    virtual void Cancel() override;
    virtual PlayRelay::FSnapshot Save() override { return PlayRelay::FSnapshot::Capture(*this); }
    virtual bool Idle() const override { return State.Data.goal == Garden::NoTarget && !State.Data.keys; }
    virtual uint64 Digest() const override { return Garden::digest(State.Data); }
    virtual bool Configure(const TMap<FString, int32>& Changes) override;
};
#endif
