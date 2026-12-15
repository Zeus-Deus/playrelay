#include "GardenMode.h"

#include "Engine/World.h"
#include "GameFramework/PlayerController.h"
#include "GardenBinding.h"
#include "GardenBoard.h"
#include "GardenHUD.h"
#include "GardenState.h"
#include "InputCoreTypes.h"
#include "Misc/App.h"
#include "Misc/CommandLine.h"

class FGardenRuntime
{
public:
#if WITH_PLAYRELAY
    FGardenBinding Binding;
    FGardenState& State;
    TUniquePtr<PlayRelay::FSession> Session;
    bool bExitOnDisconnect = false;

    explicit FGardenRuntime(uint32 Seed) : Binding(Seed), State(Binding.State)
    {
        FString Ticket;
        if (FParse::Value(FCommandLine::Get(), TEXT("PlayRelay="), Ticket))
        {
            Session = MakeUnique<PlayRelay::FSession>(TEXT("Signal Garden"), Binding);
            Binding.Register(*Session);
            bExitOnDisconnect = FParse::Param(FCommandLine::Get(), TEXT("GardenExitOnDisconnect"));
            Session->Connect(Ticket);
        }
    }
#else
    FGardenState State;
    explicit FGardenRuntime(uint32 Seed) : State(Seed) {}
#endif
    double Remainder = 0;
    uint8 Presses = 0;

    void Advance(float Delta, APlayerController* PC)
    {
        uint8 Buttons = 0;
        if (PC)
        {
            auto Down = [PC](const FKey& Key) { return PC->IsInputKeyDown(Key) || PC->WasInputKeyJustPressed(Key); };
            if (Down(EKeys::W) || Down(EKeys::Up)) Buttons |= Garden::Up;
            if (Down(EKeys::S) || Down(EKeys::Down)) Buttons |= Garden::Down;
            if (Down(EKeys::A) || Down(EKeys::Left)) Buttons |= Garden::Left;
            if (Down(EKeys::D) || Down(EKeys::Right)) Buttons |= Garden::Right;
            if (Down(EKeys::E) || Down(EKeys::SpaceBar)) Buttons |= Garden::Use;
            if (Down(EKeys::M)) Buttons |= Garden::Map;
            if (Down(EKeys::R)) Buttons |= Garden::Restart;
        }
#if WITH_PLAYRELAY
        if (Session)
        {
            Session->Tick(Delta, Buttons, PC && PC->WasInputKeyJustPressed(EKeys::Tab));
            if (!Session->IsConnected() && bExitOnDisconnect)
                FPlatformMisc::RequestExit(false);
            return;
        }
#endif
        Presses |= Buttons;
        Remainder += FMath::Clamp(Delta, 0.0f, 0.125f) * 60.0;
        while (Remainder >= 1.0)
        {
            Remainder -= 1.0;
            State.Advance(Buttons | Presses);
            Presses = 0;
        }
    }
};

AGardenMode::AGardenMode()
{
    PrimaryActorTick.bCanEverTick = true;
    PrimaryActorTick.bStartWithTickEnabled = true;
    DefaultPawnClass = nullptr;
    HUDClass = AGardenHUD::StaticClass();
}

void AGardenMode::BeginPlay()
{
    Super::BeginPlay();
    uint32 Seed = 1;
    FParse::Value(FCommandLine::Get(), TEXT("GardenSeed="), Seed);
    Runtime = MakeShared<FGardenRuntime>(Seed);
    if (auto* Player = GetWorld()->GetFirstPlayerController(); Player && FApp::CanEverRender())
    {
        Board = GetWorld()->SpawnActor<AGardenBoard>();
        Board->Setup(*Player);
        Board->Present(Runtime->State.Data);
    }
}

void AGardenMode::Tick(float DeltaSeconds)
{
    Super::Tick(DeltaSeconds);
    if (Runtime)
        Runtime->Advance(DeltaSeconds, GetWorld()->GetFirstPlayerController());
    if (Board && Runtime)
        Board->Present(Runtime->State.Data);
}

void AGardenMode::EndPlay(const EEndPlayReason::Type Reason)
{
    Runtime.Reset();
    Super::EndPlay(Reason);
}

const Garden::World* AGardenMode::State() const { return Runtime ? &Runtime->State.Data : nullptr; }
const FGardenState& AGardenMode::GameStateView() const { return Runtime->State; }

bool AGardenMode::Connected() const
{
#if WITH_PLAYRELAY
    return Runtime && Runtime->Session && Runtime->Session->IsConnected();
#else
    return false;
#endif
}

bool AGardenMode::AgentDriving() const
{
#if WITH_PLAYRELAY
    return Runtime && Runtime->Session && Runtime->Session->IsAgent();
#else
    return false;
#endif
}
