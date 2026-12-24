#include "PlayRelayPawn.h"

#include "Camera/PlayerCameraManager.h"
#include "Dom/JsonValue.h"
#include "GameFramework/Character.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "GameFramework/PlayerController.h"
#include "RelaySteer.h"
#include "RelayTargets.h"

namespace PlayRelay
{
static bool HasCrouch(const ACharacter* Character)
{
    return Character && Character->GetCharacterMovement() && Character->GetCharacterMovement()->CanEverCrouch();
}

bool FPawnWorld::EnableFirstPerson(FSession& Session)
{
    auto* PC = Pawn.IsValid() ? Cast<APlayerController>(Pawn->GetController()) : nullptr;
    if (bFirstPerson || !IsValid(PC) || !PC->IsLocalController() || !Pawn->GetMovementComponent())
        return false;
    FMechanic Controls{TEXT("first_person"), 1,
        {{TEXT("walk"), TEXT("Move relative to facing for 30 controller steps"), true, TEXT("choice"),
          {TEXT("forward"), TEXT("back"), TEXT("left"), TEXT("right")}, TEXT("walked")},
         {TEXT("look"), TEXT("Turn 45 degrees, pitch 15 degrees or level the view, also while walking"), true, TEXT("choice"),
          {TEXT("left"), TEXT("right"), TEXT("up"), TEXT("down"), TEXT("level")}, TEXT("looked")},
         {TEXT("use"), TEXT("Use the focused visible control within reach"), false, TEXT("none")}},
        [this](IWorld& World, const FString& Name, const FString& Choice)
        {
            return &World == this ? FirstPerson(Name, Choice) : FEvent::Refuse(TEXT("wrong_world"));
        }};
    if (HasCrouch(Cast<ACharacter>(Pawn.Get())))
        Controls.Actions.Add({TEXT("crouch"), TEXT("Change stance if movement and clearance permit"), true,
                              TEXT("choice"), {TEXT("lower"), TEXT("stand")}, TEXT("stance_changed")});
    bFirstPerson = Session.Register(MoveTemp(Controls));
    return bFirstPerson;
}

bool FPawnWorld::Turn(double Yaw, double Pitch, bool bLevel)
{
    auto* PC = Cast<APlayerController>(Pawn->GetController());
    if (!IsValid(PC) || PC->IsLookInputIgnored() || !IsValid(PC->PlayerCameraManager))
        return false;
    FRotator Rotation = PC->GetControlRotation().GetNormalized();
    Rotation.Yaw += Yaw;
    Rotation.Pitch = bLevel ? 0 : FMath::Clamp(Rotation.Pitch + Pitch, -89., 89.);
    auto* Camera = PC->PlayerCameraManager.Get();
    Camera->LimitViewPitch(Rotation, Camera->ViewPitchMin, Camera->ViewPitchMax);
    Camera->LimitViewYaw(Rotation, Camera->ViewYawMin, Camera->ViewYawMax);
    PC->SetControlRotation(Rotation.GetNormalized());
    return true;
}

void FPawnWorld::Face(const FVector& Point)
{
    auto* PC = Cast<APlayerController>(Pawn->GetController());
    if (!IsValid(PC) || !IsValid(PC->PlayerCameraManager))
        return;
    FVector Eye;
    FRotator View;
    PC->GetPlayerViewPoint(Eye, View);
    // Compare with the requested rotation, not the view, which lags it by a frame.
    const FRotator Error = ((Point - Eye).Rotation() - PC->GetControlRotation()).GetNormalized();
    const double Slack = FMath::Clamp(PC->PlayerCameraManager->GetFOVAngle() / 8., 1., 12.);
    const auto Beyond = [Slack](double Angle) { return Angle - FMath::Clamp(Angle, -Slack, Slack); };
    const FEase Ease;
    TurnRate.X = Ease.Next(TurnRate.X, Beyond(Error.Yaw));
    TurnRate.Y = Ease.Next(TurnRate.Y, Beyond(Error.Pitch));
    if (!TurnRate.IsNearlyZero(1e-4))
        Turn(TurnRate.X, TurnRate.Y, false);
}

void FPawnWorld::AdvanceLook()
{
    if (bLooked)
        return;
    const FEase Ease;
    TurnRate.X = Ease.Next(TurnRate.X, ToTurn.X);
    TurnRate.Y = Ease.Next(TurnRate.Y, ToTurn.Y);
    ToTurn -= TurnRate;
    Turn(TurnRate.X, TurnRate.Y, false);
    if (ToTurn.IsNearlyZero(.05))
    {
        Turn(ToTurn.X, ToTurn.Y, false);
        ToTurn = TurnRate = FVector2D::ZeroVector;
        bLooked = true;
    }
}

FEvent FPawnWorld::FirstPerson(const FString& Name, const FString& Choice)
{
    if (!CanAct())
        return FEvent::Refuse(TEXT("input_blocked"));
    if (!Goal.IsEmpty() || !Stance.IsEmpty() || (!Walk.IsEmpty() && Name != TEXT("look")))
        return FEvent::Refuse(TEXT("goal_busy"));
    if (Name == TEXT("use"))
        return Use();
    if (Name == TEXT("look"))
    {
        const auto* PC = Cast<APlayerController>(Pawn->GetController());
        if (!IsValid(PC) || PC->IsLookInputIgnored() || !IsValid(PC->PlayerCameraManager))
            return FEvent::Refuse(TEXT("input_blocked"));
        ToTurn.X += Choice == TEXT("left") ? -45 : Choice == TEXT("right") ? 45 : 0;
        if (Choice == TEXT("level"))
            ToTurn.Y = -FRotator::NormalizeAxis(PC->GetControlRotation().Pitch);
        else
            ToTurn.Y += Choice == TEXT("up") ? 15 : Choice == TEXT("down") ? -15 : 0;
        Look = Choice;
        bLooked = false;
        return {TEXT("started"), Choice, {}, TEXT("pawn")};
    }
    if (Name == TEXT("walk"))
    {
        WalkOrigin = Pawn->GetActorLocation();
        Walk = Choice;
    }
    else
    {
        auto* Character = Cast<ACharacter>(Pawn.Get());
        if (!HasCrouch(Character))
            return FEvent::Refuse(TEXT("unsupported"));
        Stance = Choice;
        bLowered = Choice == TEXT("lower");
        if (bLowered)
            Character->Crouch();
        else
            Character->UnCrouch();
    }
    Remaining = 30;
    return {TEXT("started"), Choice, {}, TEXT("pawn")};
}

void FPawnWorld::HumanInput(const FHumanInput& Input)
{
    if (!bFirstPerson || !CanAct())
        return;
    if (Input.DX || Input.DY)
        Turn(Input.DX * .1, Input.DY * -.1);
    const uint16 Changed = LastAux ^ Input.Aux;
    if (auto* Character = Cast<ACharacter>(Pawn.Get()))
    {
        if ((Changed & EAux::Crouch) && HasCrouch(Character))
        {
            bLowered = (Input.Aux & EAux::Crouch) != 0;
            if (bLowered)
                Character->Crouch();
            else
                Character->UnCrouch();
        }
        if (Changed & EAux::Jump)
        {
            if (Input.Aux & EAux::Jump)
                Character->Jump();
            else
                Character->StopJumping();
        }
    }
    if (Auxiliary && (LastAux || Input.Aux))
        Auxiliary(*Pawn.Get(), Input.Aux, LastAux);
    LastAux = Input.Aux;
}

FString FPawnWorld::Focus() const
{
    FString Best;
    double Score = TNumericLimits<double>::Max();
    FVector Eye;
    FRotator View;
    Pawn->GetActorEyesViewPoint(Eye, View);
    if (auto* PC = Cast<APlayerController>(Pawn->GetController()))
        PC->GetPlayerViewPoint(Eye, View);
    for (const auto& Target : Targets)
    {
        if ((bFirstPerson && !Target.bSupportsInteraction) || !Visible(Target))
            continue;
        const double Distance = Pawn->GetDistanceTo(Target.Actor.Get());
        if (Distance > Target.Reach)
            continue;
        const FVector Ray = (Target.Actor->GetActorLocation() - Eye).GetSafeNormal();
        const double Rank = bFirstPerson ? 1 - FVector::DotProduct(Ray, View.Vector()) : Distance;
        if (Rank < Score)
        {
            Score = Rank;
            Best = Target.Id;
        }
    }
    return Best;
}

FEvent FPawnWorld::Use()
{
    Refresh();
    const FString Id = Focus();
    return Id.IsEmpty() ? FEvent::Refuse(TEXT("out_of_range")) : Act(TEXT("interact"), Id);
}

static const TCHAR* Direction(double Bearing)
{
    return Bearing < -10 ? TEXT("left") : Bearing > 10 ? TEXT("right") : TEXT("ahead");
}

void FPawnWorld::DescribeDirection(FObject Entity, const FVector& Location) const
{
    FVector Eye;
    FRotator View;
    auto* PC = Cast<APlayerController>(Pawn->GetController());
    if (!IsValid(PC))
        return;
    PC->GetPlayerViewPoint(Eye, View);
    const FRotator Relative = ((Location - Eye).Rotation() - View).GetNormalized();
    Entity->SetStringField(TEXT("direction"), Direction(Relative.Yaw));
    Entity->SetNumberField(TEXT("bearing"), Relative.Yaw);
    Entity->SetNumberField(TEXT("elevation"), Relative.Pitch);
}

bool FPawnWorld::LooksEmpty(const FVector& Place) const
{
    // Near the middle of the view with nothing in between: the player can see that it is gone.
    FVector Eye;
    FRotator View;
    const auto* PC = Cast<APlayerController>(Pawn->GetController());
    if (!IsValid(PC))
        return false;
    PC->GetPlayerViewPoint(Eye, View);
    FHitResult Hit;
    return FVector::DotProduct((Place - Eye).GetSafeNormal(), View.Vector()) > .94 && !VisibleHit(*Pawn.Get(), Place, Hit);
}

void FPawnWorld::DescribeView(FObject Data, FObject Self) const
{
    auto* PC = Cast<APlayerController>(Pawn->GetController());
    if (!IsValid(PC))
        return;
    FVector Eye;
    FRotator View;
    PC->GetPlayerViewPoint(Eye, View);
    Self->SetNumberField(TEXT("yaw"), FRotator::NormalizeAxis(View.Yaw));
    Self->SetNumberField(TEXT("pitch"), FRotator::NormalizeAxis(View.Pitch));
    if (auto* Character = Cast<ACharacter>(Pawn.Get()))
        Self->SetBoolField(TEXT("crouched"), Character->bIsCrouched);
    Data->SetStringField(TEXT("focus"), Blocked() ? FString() : Focus());
    TArray<TSharedPtr<FJsonValue>> Obstacles;
    for (int32 Angle : {-25, 0, 25})
    {
        const FVector End = Eye + View.RotateVector(FRotator(0, Angle, 0).Vector()) * 1200;
        FHitResult Hit;
        if (!VisibleHit(*Pawn.Get(), End, Hit))
            continue;
        auto Item = MakeShared<FJsonObject>();
        Item->SetStringField(TEXT("direction"), Direction(Angle));
        Item->SetNumberField(TEXT("distance"), Hit.Distance);
        Obstacles.Add(MakeShared<FJsonValueObject>(Item));
    }
    Data->SetArrayField(TEXT("obstacles"), MoveTemp(Obstacles));
}
}
