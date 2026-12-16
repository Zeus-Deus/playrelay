#pragma once

#include "PlayRelay.h"
#include "UObject/WeakObjectPtr.h"

class AActor;
class APawn;

namespace PlayRelay
{
struct FPawnTarget
{
    FString Id;
    FString Label;
    TWeakObjectPtr<AActor> Actor;
    double Reach;
    TFunction<bool(const APawn&, const AActor&)> Visible;
    TFunction<FEvent(APawn&, AActor&)> Interact;
};

/** Opt-in ground-plane adapter for existing pawns. Bind visibility and interaction to game rules. */
class PLAYRELAY_API FPawnWorld final : public IWorld
{
public:
    explicit FPawnWorld(APawn& ControlledPawn);
    bool Add(FPawnTarget Target);
    FMechanic Movement();
    // Call after the session tick when native frames can outnumber controller steps.
    void ContinueInput();
    TFunction<FString()> Objective;
    TFunction<bool()> InputBlocked;
    TFunction<FVector(const APawn&, const AActor&)> NextWaypoint;
    TFunction<void(APawn&)> Brake;

    virtual FObject Observe() const override;
    virtual FEvent Step(uint8 Buttons) override;
    virtual void Cancel() override;
    virtual FObject Inspect() const override;

private:
    TWeakObjectPtr<APawn> Pawn;
    TArray<FPawnTarget> Targets;
    FString Goal;
    FVector Steering = FVector::ZeroVector;
    FVector LastPosition;
    int32 Stalled = 0;
    uint8 Previous = 0;
    int64 InputTicks = 0;
    bool Visible(const FPawnTarget& Target) const;
    bool Blocked() const;
    FEvent Act(const FString& Name, const FString& Id);
};
}
