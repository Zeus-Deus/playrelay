#pragma once

#include "PlayRelay.h"
#include "UObject/WeakObjectPtr.h"

// Project modules can compile their legacy binding when a stock adapter is rolled back.
#define PLAYRELAY_PAWN_EXTENSIONS 1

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
    // Optional sight test without the camera frame. Lets a first-person approach keep going
    // while the view turns; observation, interaction and arrival still require Visible.
    TFunction<bool(const APawn&, const AActor&)> Tracked = {};
};

class FPawnRoute;
class FPawnWorld;

struct FPawnOffer
{
    FString Id;
    FString Label;
    FString Destination; // a currently visible target ID
};

// Register game mechanics before the automatic session connects. Remove the delegate on unload.
DECLARE_MULTICAST_DELEGATE_ThreeParams(FOnPawnBinding, APawn&, FPawnWorld&, FSession&);
PLAYRELAY_API FOnPawnBinding& OnPawnBinding();

/** Opt-in ground-plane adapter for existing pawns. Bind visibility and interaction to game rules. */
class PLAYRELAY_API FPawnWorld final : public IWorld
{
public:
    explicit FPawnWorld(APawn& ControlledPawn);
    virtual ~FPawnWorld() override;
    bool Add(FPawnTarget Target);
    FMechanic Movement();
    // Install live tag discovery, possession/input checks, navigation and braking.
    void ConfigureDefaults();
    bool EnableFirstPerson(FSession& Session);
    bool HasNativeInput() const;
    bool CanAct() const { return Pawn.IsValid() && !Blocked(); }
    TFunction<TArray<FPawnOffer>(const TSet<FString>& VisibleIds)> Offers;
    FEvent Follow(const FString& OfferId, const FString& Completion);
    // Additional human-only controls. Zero on expiry, cancellation and handoff.
    TFunction<void(APawn&, uint16 Held, uint16 Previous)> Auxiliary;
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
    virtual bool SupportsFirstPerson() const override { return bFirstPerson; }
    virtual void HumanInput(const FHumanInput& Input) override;
    virtual void Cancel() override;
    virtual bool IsInputBlocked() const override { return !CanAct(); }
    virtual void Forget() override { Seen.Reset(); }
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
    int32 Unseen = 0;
    uint8 Previous = 0;
    int64 InputTicks = 0;
    bool bFirstPerson = false;
    uint16 LastAux = 0;
    bool bLowered = false;
    FString Stance;
    FString Walk;
    int32 Remaining = 0;
    FString Look;
    bool bLooked = false;
    FVector2D ToTurn = FVector2D::ZeroVector, TurnRate = FVector2D::ZeroVector; // yaw, pitch
    struct FSighting
    {
        TWeakObjectPtr<AActor> Actor;
        FVector Place;
        double Reach;
    };
    mutable TMap<FString, FSighting> Seen;
    FVector WalkOrigin = FVector::ZeroVector;
    FString Offer, Arrival;
    TSet<FString> VisibleIds() const;
    TArray<FPawnOffer> CurrentOffers(const TSet<FString>& InView) const;
    FEvent Move(uint8 Buttons);
    void StopMotion(bool bBrake = true);
    bool Recalled(const FPawnTarget& Target) const;
    bool LooksEmpty(const FVector& Place) const;
    void AdvanceLook();
    FEvent FirstPerson(const FString& Name, const FString& Choice);
    bool Turn(double Yaw, double Pitch, bool bLevel = false);
    FString Focus() const;
    FEvent Use();
    void DescribeView(FObject Data, FObject Self) const;
    void DescribeDirection(FObject Entity, const FVector& Location) const;
    bool Visible(const FPawnTarget& Target) const;
    bool Tracked(const FPawnTarget& Target) const;
    void Face(const FVector& Point);
    void Refresh() const;
    bool Blocked() const;
    virtual FEvent Act(const FString& Name, const FString& Id) override;
};
}
