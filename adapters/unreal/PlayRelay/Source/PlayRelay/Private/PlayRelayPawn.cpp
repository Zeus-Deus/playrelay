#include "PlayRelayPawn.h"

#include "Dom/JsonValue.h"
#include "GameFramework/Character.h"
#include "GameFramework/Pawn.h"
#include "RelayMechanics.h"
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

bool FPawnWorld::Tracked(const FPawnTarget& Target) const
{
    // Only a first-person view can follow its goal. Other cameras keep the strict rule.
    if (!bFirstPerson || !Target.Tracked)
        return Visible(Target);
    return Pawn.IsValid() && Target.Actor.IsValid() && Target.Tracked(*Pawn.Get(), *Target.Actor.Get());
}

bool FPawnWorld::Recalled(const FPawnTarget& Target) const
{
    // A player can walk back to a place he has seen, but does not know what changed behind him.
    const FSighting* Sighting = Seen.Find(Target.Id);
    return bFirstPerson && Target.Tracked && Sighting && Target.Actor.IsValid() && Sighting->Actor == Target.Actor &&
           Sighting->Place.Equals(Target.Actor->GetActorLocation(), 50);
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

TSet<FString> FPawnWorld::VisibleIds() const
{
    TSet<FString> InView;
    for (const FPawnTarget& Target : Targets)
        if (Visible(Target))
            InView.Add(Target.Id);
    return InView;
}

FObject FPawnWorld::Observe() const
{
    auto Data = MakeShared<FJsonObject>();
    auto UI = MakeShared<FJsonObject>();
    UI->SetBoolField(TEXT("menu"), Blocked());
    Data->SetObjectField(TEXT("ui"), UI);
    Data->SetStringField(TEXT("objective"), Objective ? Objective() : FString());
    Data->SetStringField(TEXT("goal"), !Offer.IsEmpty() ? Offer : !Walk.IsEmpty() ? Walk :
                         !Stance.IsEmpty() ? Stance : !Goal.IsEmpty() ? Goal : Look);
    TArray<TSharedPtr<FJsonValue>> Entities;
    if (Pawn.IsValid())
    {
        const FVector Origin = Pawn->GetActorLocation();
        auto Self = Position(Origin);
        Data->SetObjectField(TEXT("self"), Self);
        Refresh();
        const auto InView = VisibleIds();
        if (bFirstPerson)
        {
            DescribeView(Data, Self);
            for (const FPawnTarget& Target : Targets)
                if (Target.Tracked && InView.Contains(Target.Id) && (Seen.Contains(Target.Id) || Seen.Num() < 256))
                    Seen.Add(Target.Id, {Target.Actor, Target.Actor->GetActorLocation(), Target.Reach});
            // From memory only. Checking now would tell the player what happens out of view.
            TArray<TSharedPtr<FJsonValue>> Behind;
            for (auto Sighting = Seen.CreateIterator(); Sighting; ++Sighting)
            {
                const FVector Place = Sighting->Value.Place;
                if (InView.Contains(Sighting->Key))
                    continue;
                if (LooksEmpty(Place))
                {
                    Sighting.RemoveCurrent();
                    continue;
                }
                auto Memory = Position(Place);
                Memory->SetStringField(TEXT("id"), Sighting->Key);
                Memory->SetNumberField(TEXT("distance"), FVector::Distance(Origin, Place));
                Memory->SetBoolField(TEXT("here"), FVector::Distance(Origin, Place) <= Sighting->Value.Reach);
                DescribeDirection(Memory, Place);
                Behind.Add(MakeShared<FJsonValueObject>(Memory));
            }
            Behind.Sort([](const TSharedPtr<FJsonValue>& A, const TSharedPtr<FJsonValue>& B)
                { return A->AsObject()->GetNumberField(TEXT("distance")) < B->AsObject()->GetNumberField(TEXT("distance")); });
            Behind.SetNum(FMath::Min(Behind.Num(), 16));
            Data->SetArrayField(TEXT("recalled"), MoveTemp(Behind));
        }
        if (Offers)
        {
            TArray<TSharedPtr<FJsonValue>> Routes;
            for (const FPawnOffer& RouteOffer : CurrentOffers(InView))
            {
                auto Entry = MakeShared<FJsonObject>();
                Entry->SetStringField(TEXT("id"), RouteOffer.Id);
                Entry->SetStringField(TEXT("label"), RouteOffer.Label);
                Entry->SetStringField(TEXT("destination"), RouteOffer.Destination);
                Routes.Add(MakeShared<FJsonValueObject>(Entry));
            }
            Data->SetArrayField(TEXT("routes"), MoveTemp(Routes));
        }
        for (const FPawnTarget& Target : Targets)
        {
            if (!InView.Contains(Target.Id))
                continue;
            const FVector Location = Target.Actor->GetActorLocation();
            auto Entity = Position(Location);
            Entity->SetStringField(TEXT("id"), Target.Id);
            Entity->SetStringField(TEXT("label"), Target.Label);
            if (bFirstPerson)
                DescribeDirection(Entity, Location);
            if (Discover || bFirstPerson)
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
    if (!CanAct())
        return FEvent::Refuse(TEXT("input_blocked"), {}, TEXT("ui"));
    Refresh();
    for (const FPawnTarget& Target : Targets)
    {
        const bool bApproach = Name == TEXT("approach");
        if (Target.Id != Id || !(Visible(Target) || (bApproach && Recalled(Target))))
            continue;
        if (bApproach)
        {
            // Walk on from the last leg instead of stopping dead between two.
            StopMotion(!bFirstPerson);
            Look.Reset();
            bLooked = false;
            ToTurn = FVector2D::ZeroVector;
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

TArray<FPawnOffer> FPawnWorld::CurrentOffers(const TSet<FString>& InView) const
{
    TArray<FPawnOffer> Result;
    if (!Offers || Blocked())
        return Result;
    const auto Candidates = Offers(InView);
    TMap<FString, int32> Counts;
    for (const auto& Item : Candidates)
        ++Counts.FindOrAdd(Item.Id);
    for (const auto& Item : Candidates)
        if (Counts[Item.Id] == 1 && !Item.Label.IsEmpty() && IsRelayId(Item.Id) &&
            InView.Contains(Item.Destination))
            Result.Add(Item);
    return Result;
}

FEvent FPawnWorld::Follow(const FString& OfferId, const FString& Completion)
{
    if (!CanAct() || Completion.IsEmpty())
        return FEvent::Refuse(TEXT("input_blocked"));
    Refresh();
    for (const auto& Item : CurrentOffers(VisibleIds()))
    {
        if (Item.Id != OfferId)
            continue;
        FEvent Result = Act(TEXT("approach"), Item.Destination);
        if (Result.Kind == TEXT("started"))
        {
            Offer = OfferId;
            Arrival = Completion;
            Result.Target = OfferId;
        }
        return Result;
    }
    return FEvent::Refuse(TEXT("unknown_target"));
}

void FPawnWorld::Cancel()
{
    StopMotion();
    Look.Reset();
    bLooked = false;
    ToTurn = TurnRate = FVector2D::ZeroVector;
    if (Pawn.IsValid())
    {
        if (auto* Character = Cast<ACharacter>(Pawn.Get()))
        {
            if (bLowered)
                Character->UnCrouch();
            if (LastAux & EAux::Jump)
                Character->StopJumping();
        }
        if (Auxiliary && LastAux)
            Auxiliary(*Pawn.Get(), 0, LastAux);
    }
    bLowered = false;
    LastAux = 0;
}

void FPawnWorld::StopMotion(bool bBrake)
{
    if (Pawn.IsValid() && (!Goal.IsEmpty() || Previous != 0))
    {
        Pawn->ConsumeMovementInputVector();
        if (bBrake && Brake)
            Brake(*Pawn.Get());
    }
    Walk.Reset();
    Stance.Reset();
    Offer.Reset();
    Arrival.Reset();
    Goal.Reset();
    GoalActor.Reset();
    Route->Reset();
    BestDistance = TNumericLimits<double>::Max();
    Steering = FVector::ZeroVector;
    Previous = 0;
    Stalled = 0;
    Unseen = 0;
}

void FPawnWorld::ContinueInput()
{
    // Movement components consume input every engine frame, even between fixed simulation steps.
    if (Steering.IsZero() || !Pawn.IsValid() || Blocked() || !Pawn->GetPendingMovementInputVector().IsZero())
        return;
    if (!Goal.IsEmpty())
    {
        const auto* Target = Targets.FindByPredicate([&](const FPawnTarget& Entry) { return Entry.Id == Goal; });
        if (!Target || Target->Actor != GoalActor || !Tracked(*Target) || Pawn->GetDistanceTo(Target->Actor.Get()) <= Target->Reach)
            return;
    }
    Pawn->AddMovementInput(Steering);
}

FEvent FPawnWorld::Step(uint8 Buttons)
{
    if (Look.IsEmpty() && Goal.IsEmpty())
        TurnRate = FVector2D::ZeroVector;
    if (!Look.IsEmpty() && CanAct())
        AdvanceLook();
    if (Offer.IsEmpty())
    {
        FEvent Result = Move(Buttons);
        if (Result.Kind.IsEmpty() && bLooked)
        {
            Result = {TEXT("looked"), Look, {}, TEXT("pawn")};
            bLooked = false;
            Look.Reset();
        }
        return Result;
    }
    const FString Id = Offer;
    const FString Completion = Arrival;
    if (CanAct() && !CurrentOffers(VisibleIds()).ContainsByPredicate([&](const FPawnOffer& Item)
        { return Item.Id == Id && Item.Destination == Goal; }))
    {
        Cancel();
        return FEvent::Refuse(TEXT("target_lost"), Id, TEXT("pawn"));
    }
    FEvent Result = Move(Buttons);
    if (!Result.Kind.IsEmpty())
    {
        if (Result.Kind == TEXT("arrived"))
            Result.Kind = Completion;
        Result.Target = Id;
    }
    return Result;
}

FEvent FPawnWorld::Move(uint8 Buttons)
{
    if (!Pawn.IsValid() || Blocked())
    {
        const FString Id = !Walk.IsEmpty() ? Walk : !Stance.IsEmpty() ? Stance : !Goal.IsEmpty() ? Goal : Look;
        Cancel();
        return Id.IsEmpty() ? FEvent{} : FEvent::Refuse(TEXT("interrupted"), Id, TEXT("pawn"));
    }
    const FVector Origin = Pawn->GetActorLocation();
    if (!Stance.IsEmpty())
    {
        const auto* Character = Cast<ACharacter>(Pawn.Get());
        if (Character && Character->bIsCrouched == bLowered)
        {
            const FString Choice = Stance;
            Stance.Reset();
            return {TEXT("stance_changed"), Choice, {}, TEXT("pawn")};
        }
        if (--Remaining <= 0)
        {
            const FString Choice = Stance;
            Cancel();
            return FEvent::Refuse(TEXT("blocked"), Choice);
        }
        return {};
    }
    if (!Walk.IsEmpty())
    {
        if (Remaining-- <= 0)
        {
            const FString Choice = Walk;
            const bool bMoved = FVector::DotProduct(Origin - WalkOrigin, Steering) > 1;
            StopMotion();
            return bMoved ? FEvent{TEXT("walked"), Choice, {}, TEXT("pawn")}
                          : FEvent::Refuse(TEXT("no_progress"), Choice);
        }
        Buttons = Walk == TEXT("forward") ? Up : Walk == TEXT("back") ? Down : Walk == TEXT("left") ? Left : Right;
    }
    const bool bUse = (Buttons & EButton::Interact) && !(Previous & EButton::Interact);
    Previous = Buttons;
    if (Goal.IsEmpty())
    {
        const FVector Axis(!!(Buttons & Up) - !!(Buttons & Down), !!(Buttons & Right) - !!(Buttons & Left), 0);
        Steering = Axis.GetSafeNormal();
        if (bFirstPerson)
            Steering = FRotator(0, Pawn->GetControlRotation().Yaw, 0).RotateVector(Steering);
        if (!Steering.IsZero())
            Pawn->AddMovementInput(Steering);
        if (bUse)
            return Use();
        return {};
    }
    const FString Id = Goal;
    if (--RefreshIn <= 0)
    {
        Refresh();
        RefreshIn = 12;
    }
    const auto* Target = Targets.FindByPredicate([&](const FPawnTarget& Entry) { return Entry.Id == Id; });
    if (!Target || Target->Actor != GoalActor || !Tracked(*Target))
    {
        Cancel();
        return FEvent::Refuse(TEXT("target_lost"), Id, TEXT("pawn"));
    }
    const FVector Destination = Target->Actor->GetActorLocation();
    if (bFirstPerson)
        Face(Destination);
    if (FVector::Distance(Origin, Destination) <= Target->Reach)
    {
        if (Visible(*Target))
        {
            StopMotion(!bFirstPerson);
            return {TEXT("arrived"), Id, {}, TEXT("pawn")};
        }
        // Within reach but outside the frame. Stand still while the view catches up.
        Steering = FVector::ZeroVector;
        Pawn->ConsumeMovementInputVector();
        if (Brake)
            Brake(*Pawn.Get());
        if (++Unseen < 60)
            return {};
        Cancel();
        return FEvent::Refuse(TEXT("out_of_view"), Id, TEXT("pawn"));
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
