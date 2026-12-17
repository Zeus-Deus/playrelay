#include "Modules/ModuleManager.h"

#include "Engine/GameInstance.h"
#include "Engine/World.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "GameFramework/FloatingPawnMovement.h"
#include "GameFramework/Pawn.h"
#include "GameFramework/PlayerController.h"
#include "InputCoreTypes.h"
#include "Misc/App.h"
#include "Misc/CommandLine.h"
#include "PlayRelayPawn.h"
#include "RelayTargets.h"

namespace PlayRelay
{
FOnPawnBinding& OnPawnBinding()
{
    static FOnPawnBinding Hooks;
    return Hooks;
}

void FPawnWorld::ConfigureDefaults()
{
    InputBlocked = [this]()
    {
        APawn* Current = Pawn.Get();
        auto* PC = Current ? Cast<APlayerController>(Current->GetController()) : nullptr;
        return !IsValid(PC) || !PC->IsLocalController() || PC->GetPawn() != Current ||
               !PC->InputEnabled() || !Current->InputEnabled() || Current->IsMoveInputIgnored() ||
               !Current->GetWorld() || Current->GetWorld()->IsPaused() || PC->bCinematicMode;
    };
    Brake = [this](APawn& Actor)
    {
        if (auto* Floating = Cast<UFloatingPawnMovement>(Actor.GetMovementComponent()))
            Floating->StopMovementImmediately();
        if (bFirstPerson)
            if (auto* Walking = Cast<UCharacterMovementComponent>(Actor.GetMovementComponent());
                Walking && Walking->IsMovingOnGround())
                Walking->StopMovementImmediately();
    };
    Discover = DiscoverTargets;
    bUseNavigation = true;
}

bool FPawnWorld::HasNativeInput() const
{
    auto* PC = Pawn.IsValid() ? Cast<APlayerController>(Pawn->GetController()) : nullptr;
    if (!IsValid(PC))
        return false;
    return PC->IsInputKeyDown(EKeys::W) || PC->IsInputKeyDown(EKeys::A) ||
        PC->IsInputKeyDown(EKeys::S) || PC->IsInputKeyDown(EKeys::D) || PC->IsInputKeyDown(EKeys::E) ||
        PC->IsInputKeyDown(EKeys::LeftMouseButton) || PC->IsInputKeyDown(EKeys::F7) ||
        FMath::Abs(PC->GetInputAnalogKeyState(EKeys::Gamepad_LeftX)) > 0.2f ||
        FMath::Abs(PC->GetInputAnalogKeyState(EKeys::Gamepad_LeftY)) > 0.2f ||
        (bFirstPerson && (PC->IsInputKeyDown(EKeys::LeftControl) || PC->IsInputKeyDown(EKeys::C) ||
            PC->IsInputKeyDown(EKeys::SpaceBar) || PC->IsInputKeyDown(EKeys::LeftShift) ||
            PC->IsInputKeyDown(EKeys::RightMouseButton) ||
            FMath::Abs(PC->GetInputAnalogKeyState(EKeys::MouseX)) > 0.01f ||
            FMath::Abs(PC->GetInputAnalogKeyState(EKeys::MouseY)) > 0.01f ||
            FMath::Abs(PC->GetInputAnalogKeyState(EKeys::Gamepad_RightX)) > 0.2f ||
            FMath::Abs(PC->GetInputAnalogKeyState(EKeys::Gamepad_RightY)) > 0.2f));
}

class FAutoModule final : public IModuleInterface
{
public:
    virtual void StartupModule() override
    {
        const TCHAR* Args = FCommandLine::Get();
        if (IsRunningCommandlet() || !FParse::Param(Args, TEXT("PlayRelayAuto")) ||
            !FParse::Value(Args, TEXT("PlayRelay="), Ticket) || Ticket.IsEmpty())
            return;
        FWorldDelegates::OnWorldTickStart.AddRaw(this, &FAutoModule::Tick);
        FWorldDelegates::OnWorldCleanup.AddRaw(this, &FAutoModule::Cleanup);
    }

    virtual void ShutdownModule() override
    {
        FWorldDelegates::OnWorldTickStart.RemoveAll(this);
        FWorldDelegates::OnWorldCleanup.RemoveAll(this);
        Reset();
    }

private:
    FString Ticket;
    TWeakObjectPtr<UWorld> BoundWorld;
    TWeakObjectPtr<APawn> BoundPawn;
    TUniquePtr<FPawnWorld> Binding;
    TUniquePtr<FSession> Session;

    void Reset()
    {
        Session.Reset(); // Revoke the seat before releasing its world.
        Binding.Reset();
        BoundPawn.Reset();
        BoundWorld.Reset();
    }

    void Cleanup(UWorld* World, bool, bool)
    {
        if (World == BoundWorld.Get())
            Reset();
    }

    void Bind(APawn& Pawn)
    {
        BoundPawn = &Pawn;
        BoundWorld = Pawn.GetWorld();
        Binding = MakeUnique<FPawnWorld>(Pawn);
        Binding->ConfigureDefaults();
        Session = MakeUnique<FSession>(FApp::GetProjectName(), *Binding);
        const bool bRegistered = Session->Register(Binding->Movement());
        if (FParse::Param(FCommandLine::Get(), TEXT("PlayRelayFirstPerson")))
            Binding->EnableFirstPerson(*Session);
        OnPawnBinding().Broadcast(Pawn, *Binding, *Session);
        if (!bRegistered || !Session->Connect(Ticket))
        {
            Reset();
            Ticket.Reset();
        }
    }

    void Tick(UWorld* World, ELevelTick, float DeltaSeconds)
    {
        if (Ticket.IsEmpty() || World->WorldType != EWorldType::Game || !World->HasBegunPlay() ||
            (BoundWorld.IsValid() && World != BoundWorld.Get()))
            return;
        auto* Instance = World->GetGameInstance();
        auto* PC = World->GetFirstPlayerController();
        APawn* Pawn = IsValid(PC) && PC->IsLocalController() ? PC->GetPawn() : nullptr;
        if (World->GetNetMode() != NM_Standalone || !Instance || Instance->GetNumLocalPlayers() != 1 ||
            !IsValid(Pawn) || Pawn->GetController() != PC || !Pawn->HasActorBegunPlay())
        {
            Reset();
            return;
        }
        if (Session && Pawn != BoundPawn.Get())
        {
            Reset();
            return;
        }
        if (!Session)
            Bind(*Pawn);
        if (!Session)
            return;

        // The game handles native input. Only transfer authority, never synthesize another keypress.
        const bool bNative = Binding->HasNativeInput();
        Session->Tick(DeltaSeconds, 0, PC->WasInputKeyJustPressed(EKeys::F8), bNative);
        if (Session->IsConnected())
            Binding->ContinueInput();
        else
        {
            Reset();
            Ticket.Reset();
        }
    }
};
}

IMPLEMENT_MODULE(PlayRelay::FAutoModule, PlayRelay)
