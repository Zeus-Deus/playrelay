#include "LatchMode.h"

#include "Engine/World.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "GameFramework/PlayerController.h"
#include "InputCoreTypes.h"
#include "Misc/CommandLine.h"

#if LATCH_WITH_RELAY && __has_include("PlayRelayPawn.h")
#include "PlayRelayPawn.h"
#endif

ALatchWalker::ALatchWalker()
{
    GetCharacterMovement()->GetNavAgentPropertiesRef().bCanCrouch = true;
    SetSprint(false);
}

void ALatchWalker::SetSprint(bool bFast)
{
    GetCharacterMovement()->MaxWalkSpeed = bFast ? 600 : 360;
}

void ALatchWalker::Tick(float DeltaSeconds)
{
    Super::Tick(DeltaSeconds);
    auto* PC = Cast<APlayerController>(GetController());
    if (!PC || !PC->IsLocalController() || !InputEnabled() || !PC->InputEnabled() || PC->bCinematicMode)
        return;
    const FRotator Facing(0, PC->GetControlRotation().Yaw, 0);
    const FVector Axis(PC->IsInputKeyDown(EKeys::W) - PC->IsInputKeyDown(EKeys::S),
                       PC->IsInputKeyDown(EKeys::D) - PC->IsInputKeyDown(EKeys::A), 0);
    if (!Axis.IsZero())
        AddMovementInput(Facing.RotateVector(Axis.GetSafeNormal()));
    float X, Y;
    PC->GetInputMouseDelta(X, Y);
    AddControllerYawInput(X * .1f);
    AddControllerPitchInput(-Y * .1f);
    if (PC->WasInputKeyJustPressed(EKeys::LeftControl)) Crouch();
    if (PC->WasInputKeyJustReleased(EKeys::LeftControl)) UnCrouch();
    if (PC->WasInputKeyJustPressed(EKeys::SpaceBar)) Jump();
    if (PC->WasInputKeyJustReleased(EKeys::SpaceBar)) StopJumping();
    if (PC->WasInputKeyJustPressed(EKeys::LeftShift)) SetSprint(true);
    if (PC->WasInputKeyJustReleased(EKeys::LeftShift)) SetSprint(false);
}

#if defined(PLAYRELAY_PAWN_EXTENSIONS)
class FLatchBinding
{
    bool bBrass = false;
    PlayRelay::FPawnWorld World;
    PlayRelay::FSession Session; // destroyed before World

public:
    explicit FLatchBinding(ALatchWalker& Player) : World(Player), Session(TEXT("Latch"), World)
    {
        World.ConfigureDefaults();
        World.Objective = [this]() { return bBrass ? TEXT("Follow the brass signal") : TEXT("Select a signal"); };
        World.Offers = [this](const TSet<FString>& Visible)
        {
            TArray<PlayRelay::FPawnOffer> Offers;
            if (bBrass && Visible.Contains(TEXT("gate")))
                Offers.Add({TEXT("aisle"), TEXT("Brass aisle"), TEXT("gate")});
            return Offers;
        };
        World.Auxiliary = [this](APawn& Pawn, uint16 Held, uint16 Previous)
        {
            if ((Held ^ Previous) & PlayRelay::Sprint)
                CastChecked<ALatchWalker>(&Pawn)->SetSprint((Held & PlayRelay::Sprint) != 0);
            if (Held & ~Previous & PlayRelay::Primary) bBrass = true;
            if (Held & ~Previous & PlayRelay::Secondary) bBrass = false;
        };
    }

    bool Connect(const FString& Ticket)
    {
        PlayRelay::FMechanic Signals{TEXT("latch.signals"), 1,
            {{TEXT("signal"), TEXT("Select a signal while controls are enabled"), true,
              TEXT("choice"), {TEXT("brass"), TEXT("off")}},
             {TEXT("follow"), TEXT("Follow a visible, signalled aisle"), true, TEXT("route"), {}, TEXT("at_gate")}},
            [this](PlayRelay::IWorld&, const FString& Name, const FString& Target)
            {
                if (!World.CanAct())
                    return PlayRelay::FEvent::Refuse(TEXT("input_blocked"));
                if (Name == TEXT("follow"))
                    return World.Follow(Target, TEXT("at_gate"));
                bBrass = Target == TEXT("brass");
                return PlayRelay::FEvent{TEXT("selected"), Target, {}, TEXT("signals")};
            }};
        return Session.Register(World.Movement()) && World.EnableFirstPerson(Session) &&
               Session.Register(MoveTemp(Signals)) && Session.Connect(Ticket);
    }

    void Tick(APlayerController& PC, float DeltaSeconds)
    {
        Session.Tick(DeltaSeconds, 0, PC.WasInputKeyJustPressed(EKeys::F8), World.HasNativeInput());
        if (Session.IsConnected())
            World.ContinueInput();
    }
};
#endif

void ALatchMode::TickBinding(float DeltaSeconds)
{
#if defined(PLAYRELAY_PAWN_EXTENSIONS)
    auto* PC = GetWorld()->GetFirstPlayerController();
    auto* Player = PC ? Cast<ALatchWalker>(PC->GetPawn()) : nullptr;
    if (!IsValid(Player) || !PC->IsLocalController() || GetNetMode() != NM_Standalone)
    {
        Binding.Reset();
        return;
    }
    if (!Binding)
    {
        FString Ticket;
        if (FParse::Param(FCommandLine::Get(), TEXT("PlayRelayAuto")) ||
            !FParse::Value(FCommandLine::Get(), TEXT("PlayRelay="), Ticket))
            return;
        Binding = MakeShared<FLatchBinding>(*Player);
        if (!Binding->Connect(Ticket))
            return;
    }
    Binding->Tick(*PC, DeltaSeconds);
#endif
}

void ALatchMode::EndPlay(const EEndPlayReason::Type Reason)
{
    StopKeys();
    Binding.Reset();
    Super::EndPlay(Reason);
}
