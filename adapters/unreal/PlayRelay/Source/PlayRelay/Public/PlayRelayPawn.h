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
    FString Kind = {};
    TArray<FString> Links = {};
    bool bSupportsInteraction = true;
};

class FPawnRoute;

/** Opt-in ground-plane adapter for existing pawns. Bind visibility and interaction to game rules. */
class PLAYRELAY_API FPawnWorld final : public IWorld
{
public:
    explicit FPawnWorld(APawn& ControlledPawn);
    virtual ~FPawnWorld() override;
    bool Add(FPawnTarget Target);
    FMechanic Movement();
    // Call after the session tick when native frames can outnumber controller steps.
    void ContinueInput();
    TFunction<FString()> Objective;
    TFunction<bool()> InputBlocked;
    TFunction<FVector(const APawn&, const AActor&)> NextWaypoint;
    TFunction<void(APawn&)> Brake;
    // Alternative to a fixed set of Add() registrations. Return only unambiguous live IDs.
    TFunction<TArray<FPawnTarget>(APawn&)> Discover;
    bool bUseNavigation = false;

    virtual FObject Observe() const override;
    virtual FEvent Step(uint8 Buttons) override;
    virtual void Cancel() override;
    virtual FObject Inspect() const override;

private:
    TWeakObjectPtr<APawn> Pawn;
    mutable TArray<FPawnTarget> Targets;
    TWeakObjectPtr<AActor> GoalActor;
    TUniquePtr<FPawnRoute> Route;
    int32 RefreshIn = 0;
    FString Goal;
    FVector Steering = FVector::ZeroVector;
    double BestDistance = TNumericLimits<double>::Max();
    FVector LastPoint = FVector::ZeroVector;
    int32 Stalled = 0;
    uint8 Previous = 0;
    int64 InputTicks = 0;
    bool Visible(const FPawnTarget& Target) const;
    void Refresh() const;
    bool Blocked() const;
    FEvent Act(const FString& Name, const FString& Id);
};
}
