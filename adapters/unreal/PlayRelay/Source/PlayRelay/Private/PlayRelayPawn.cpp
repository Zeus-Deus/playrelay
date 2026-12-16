#include "PlayRelayPawn.h"

#include "Dom/JsonValue.h"
#include "GameFramework/Pawn.h"
#include "RelayRoute.h"

namespace PlayRelay
{
FPawnWorld::FPawnWorld(APawn& ControlledPawn) : Pawn(&ControlledPawn), Route(MakeUnique<FPawnRoute>()) {}
FPawnWorld::~FPawnWorld() = default;

void FPawnWorld::Refresh() const
{
    if (Discover && Pawn.IsValid())
        Targets = Discover(*Pawn.Get());
}

bool FPawnWorld::Add(FPawnTarget Target)
{
    if (!Target.Actor.IsValid() || Target.Id.IsEmpty() || !Target.Visible || !Target.Interact ||
        !FMath::IsFinite(Target.Reach) || Target.Reach <= 0 ||
        Targets.ContainsByPredicate([&](const FPawnTarget& Other) { return Other.Id == Target.Id; }))
        return false;
    Targets.Add(MoveTemp(Target));
    return true;
}

bool FPawnWorld::Visible(const FPawnTarget& Target) const
{
    return Pawn.IsValid() && Target.Actor.IsValid() && Target.Visible(*Pawn.Get(), *Target.Actor.Get());
}

bool FPawnWorld::Blocked() const { return InputBlocked && InputBlocked(); }

static FObject Position(const FVector& Point)
{
    auto Out = MakeShared<FJsonObject>();
    Out->SetNumberField(TEXT("x"), Point.X);
    Out->SetNumberField(TEXT("y"), Point.Y);
    Out->SetNumberField(TEXT("z"), Point.Z);
    return Out;
}

FObject FPawnWorld::Observe() const
{
    auto Data = MakeShared<FJsonObject>();
    auto UI = MakeShared<FJsonObject>();
    UI->SetBoolField(TEXT("menu"), Blocked());
    Data->SetObjectField(TEXT("ui"), UI);
    Data->SetStringField(TEXT("objective"), Objective ? Objective() : FString());
    Data->SetStringField(TEXT("goal"), Goal);
    TArray<TSharedPtr<FJsonValue>> Entities;
    if (Pawn.IsValid())
    {
        const FVector Origin = Pawn->GetActorLocation();
        Data->SetObjectField(TEXT("self"), Position(Origin));
        Refresh();
        TSet<FString> InView;
        for (const FPawnTarget& Target : Targets)
            if (Visible(Target))
                InView.Add(Target.Id);
        for (const FPawnTarget& Target : Targets)
        {
            if (!InView.Contains(Target.Id))
                continue;
            const FVector Location = Target.Actor->GetActorLocation();
            auto Entity = Position(Location);
            Entity->SetStringField(TEXT("id"), Target.Id);
            Entity->SetStringField(TEXT("label"), Target.Label);
            if (Discover)
            {
                if (!Target.Kind.IsEmpty())
                    Entity->SetStringField(TEXT("kind"), Target.Kind);
                TArray<TSharedPtr<FJsonValue>> Links, Actions;
                for (const FString& Link : Target.Links)
                    if (InView.Contains(Link))
                        Links.Add(MakeShared<FJsonValueString>(Link));
                Actions.Add(MakeShared<FJsonValueString>(TEXT("approach")));
                if (Target.bSupportsInteraction)
                    Actions.Add(MakeShared<FJsonValueString>(TEXT("interact")));
                Entity->SetArrayField(TEXT("links"), MoveTemp(Links));
                Entity->SetArrayField(TEXT("affordances"), MoveTemp(Actions));
            }
            Entity->SetNumberField(TEXT("distance"), FVector::Distance(Origin, Location));
            Entity->SetNumberField(TEXT("reach"), Target.Reach);
            Entity->SetBoolField(TEXT("in_range"), FVector::Distance(Origin, Location) <= Target.Reach);
            Entities.Add(MakeShared<FJsonValueObject>(Entity));
        }
    }
    Data->SetArrayField(TEXT("entities"), MoveTemp(Entities));
    return Data;
}

FObject FPawnWorld::Inspect() const
{
    auto Data = MakeShared<FJsonObject>();
    Data->SetNumberField(TEXT("input_ticks"), InputTicks);
    Data->SetNumberField(TEXT("stalled"), Stalled);
    Data->SetNumberField(TEXT("nav_paths"), Route->Paths);
    Data->SetNumberField(TEXT("nav_turns"), Route->Turns);
    Data->SetBoolField(TEXT("possessed"), Pawn.IsValid() && Pawn->GetController());
    return Data;
}

FMechanic FPawnWorld::Movement()
{
    return {TEXT("pawn"), 1,
            {{TEXT("approach"), TEXT("Visible target with an accessible route"), true},
             {TEXT("interact"), TEXT("Visible target within interaction reach"), true}},
            [this](IWorld& World, const FString& Action, const FString& Target)
            {
                if (&World != this)
                    return FEvent::Refuse(TEXT("wrong_world"));
                return Act(Action, Target);
            }};
}

FEvent FPawnWorld::Act(const FString& Name, const FString& Id)
{
    if (Blocked())
        return FEvent::Refuse(TEXT("input_blocked"), {}, TEXT("ui"));
    Refresh();
    for (const FPawnTarget& Target : Targets)
    {
        if (Target.Id != Id || !Visible(Target))
            continue;
        if (Name == TEXT("approach"))
        {
            Cancel();
            Goal = Id;
            GoalActor = Target.Actor;
            RefreshIn = 12;
            return {TEXT("started"), Id, {}, TEXT("pawn")};
        }
        if (FVector::Distance(Pawn->GetActorLocation(), Target.Actor->GetActorLocation()) > Target.Reach)
            return FEvent::Refuse(TEXT("out_of_range"), Id, TEXT("pawn"));
        return Target.Interact(*Pawn.Get(), *Target.Actor.Get());
    }
    return FEvent::Refuse(TEXT("unknown_target"));
}

void FPawnWorld::Cancel()
{
    if (Pawn.IsValid() && (!Goal.IsEmpty() || Previous != 0))
    {
        Pawn->ConsumeMovementInputVector();
        if (Brake)
            Brake(*Pawn.Get());
    }
    Goal.Reset();
    GoalActor.Reset();
    Route->Reset();
    BestDistance = TNumericLimits<double>::Max();
    Steering = FVector::ZeroVector;
    Previous = 0;
    Stalled = 0;
}

void FPawnWorld::ContinueInput()
{
    // Movement components consume input every engine frame, even between fixed simulation steps.
    if (Steering.IsZero() || !Pawn.IsValid() || Blocked() || !Pawn->GetPendingMovementInputVector().IsZero())
        return;
    if (!Goal.IsEmpty())
    {
        const auto* Target = Targets.FindByPredicate([&](const FPawnTarget& Entry) { return Entry.Id == Goal; });
        if (!Target || Target->Actor != GoalActor || !Visible(*Target) || Pawn->GetDistanceTo(Target->Actor.Get()) <= Target->Reach)
            return;
    }
    Pawn->AddMovementInput(Steering);
}

FEvent FPawnWorld::Step(uint8 Buttons)
{
    if (!Pawn.IsValid() || Blocked())
    {
        const FString Id = Goal;
        Cancel();
        return Id.IsEmpty() ? FEvent{} : FEvent::Refuse(TEXT("interrupted"), Id, TEXT("pawn"));
    }
    const FVector Origin = Pawn->GetActorLocation();
    const bool bUse = (Buttons & EButton::Interact) && !(Previous & EButton::Interact);
    Previous = Buttons;
    if (Goal.IsEmpty())
    {
        const FVector Axis(!!(Buttons & Up) - !!(Buttons & Down), !!(Buttons & Right) - !!(Buttons & Left), 0);
        Steering = Axis.GetSafeNormal();
        if (!Steering.IsZero())
            Pawn->AddMovementInput(Steering);
        if (bUse)
        {
            Refresh();
            const FPawnTarget* Best = nullptr;
            double Distance = TNumericLimits<double>::Max();
            for (const FPawnTarget& Target : Targets)
            {
                if (!Visible(Target))
                    continue;
                const double D = FVector::Distance(Origin, Target.Actor->GetActorLocation());
                if (D <= Target.Reach && D < Distance)
                {
                    Distance = D;
                    Best = &Target;
                }
            }
            return Best ? Act(TEXT("interact"), FString(Best->Id)) : FEvent::Refuse(TEXT("out_of_range"));
        }
        return {};
    }
    const FString Id = Goal;
    if (--RefreshIn <= 0)
    {
        Refresh();
        RefreshIn = 12;
    }
    const auto* Target = Targets.FindByPredicate([&](const FPawnTarget& Entry) { return Entry.Id == Id; });
    if (!Target || Target->Actor != GoalActor || !Visible(*Target))
    {
        Cancel();
        return FEvent::Refuse(TEXT("target_lost"), Id, TEXT("pawn"));
    }
    const FVector Destination = Target->Actor->GetActorLocation();
    if (FVector::Distance(Origin, Destination) <= Target->Reach)
    {
        Cancel();
        return {TEXT("arrived"), Id, {}, TEXT("pawn")};
    }
    FVector Point = NextWaypoint ? NextWaypoint(*Pawn.Get(), *Target->Actor.Get()) : Destination;
    if (bUseNavigation && !NextWaypoint && !Route->Next(*Pawn.Get(), Destination, Target->Reach, Point))
    {
        Steering = FVector::ZeroVector;
        Pawn->ConsumeMovementInputVector();
        if (Brake)
            Brake(*Pawn.Get());
        if (++Stalled < 60)
            return {};
        Cancel();
        return FEvent::Refuse(TEXT("route_blocked"), Id, TEXT("pawn"));
    }
    // Sliding sideways against a wall is not progress. Try one fresh route before giving up.
    const double Distance = FVector::Dist2D(Origin, Point);
    if (Distance + 1 <= BestDistance || !Point.Equals(LastPoint, 10))
    {
        BestDistance = Distance;
        LastPoint = Point;
        Stalled = 0;
    }
    if (Stalled == 60)
        Route->Reset();
    if (++Stalled > 120)
    {
        Cancel();
        return FEvent::Refuse(TEXT("no_progress"), Id, TEXT("pawn"));
    }
    Steering = (Point - Origin).GetSafeNormal2D();
    Pawn->AddMovementInput(Steering);
    ++InputTicks;
    return {};
}
}
