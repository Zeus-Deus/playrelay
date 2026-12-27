#include "LatchMode.h"

#include "Camera/PlayerCameraManager.h"
#include "Components/StaticMeshComponent.h"
#include "Engine/StaticMesh.h"
#include "Engine/World.h"
#include "EngineUtils.h"
#include "GameFramework/DefaultPawn.h"
#include "GameFramework/FloatingPawnMovement.h"
#include "GameFramework/PlayerController.h"
#include "InputCoreTypes.h"
#include "Misc/CommandLine.h"
#include "Modules/ModuleManager.h"

IMPLEMENT_PRIMARY_GAME_MODULE(FDefaultGameModuleImpl, Latch, "Latch");

ALatchDoor::ALatchDoor()
{
    GetStaticMeshComponent()->SetMobility(EComponentMobility::Movable);
}

bool ALatchDoor::TryInteract(APawn* Player)
{
    if (!IsValid(Player) || !Player->IsPlayerControlled() || IsHidden() || GetDistanceTo(Player) > 160)
        return false;
    if (OnUse)
        return OnUse(*Player);
    if (bLocked)
    {
        UE_LOG(LogTemp, Display, TEXT("Latch: locked"));
        return false;
    }
    SetActorEnableCollision(false);
    SetActorHiddenInGame(true);
    UE_LOG(LogTemp, Display, TEXT("Latch: opened, collision=%d"), GetActorEnableCollision());
    return true;
}

ALatchMode::ALatchMode()
{
    DefaultPawnClass = FParse::Param(FCommandLine::Get(), TEXT("PlayRelayFirstPerson"))
        ? ALatchWalker::StaticClass() : ADefaultPawn::StaticClass();
    PrimaryActorTick.bCanEverTick = true;
    PrimaryActorTick.bStartWithTickEnabled = true;
}

void ALatchMode::BeginPlay()
{
    Super::BeginPlay();
    StartKeys();
    auto* PC = GetWorld()->GetFirstPlayerController();
    APawn* Pawn = PC->GetPawn();
    if (auto* Floating = Cast<UFloatingPawnMovement>(Pawn->GetMovementComponent()))
        Floating->MaxSpeed = 360;
    else
    {
        auto* Floor = GetWorld()->SpawnActor<AStaticMeshActor>();
        auto* Mesh = Floor->GetStaticMeshComponent();
        Mesh->SetMobility(EComponentMobility::Movable);
        Mesh->SetStaticMesh(LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Cube.Cube")));
        Floor->SetActorScale3D(FVector(40, 20, .4));
        Floor->SetActorLocation(Pawn->GetActorLocation() + FVector(800, 0, -110));
    }
    PC->SetControlRotation(FRotator::ZeroRotator);
    if (FParse::Param(FCommandLine::Get(), TEXT("LatchRooms")))
    {
        BuildRooms(Pawn->GetActorLocation());
        return;
    }
    const bool bMarked = !FParse::Param(FCommandLine::Get(), TEXT("NoMarkers"));
    auto* Cube = LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Cube.Cube"));
    auto Door = [&](int32 X, int32 Y, const TCHAR* Tag)
    {
        auto* Actor = GetWorld()->SpawnActor<ALatchDoor>();
        Actor->GetStaticMeshComponent()->SetStaticMesh(Cube);
        const bool bWalking = Pawn->IsA<ALatchWalker>();
        Actor->SetActorLocation(Pawn->GetActorLocation() + FVector(X, Y, bWalking ? 45 : 0));
        if (bWalking)
            Actor->SetActorScale3D(FVector(1, 2, 2));
        if (bMarked && Tag)
            Actor->Tags.Add(FName(Tag));
        return Actor;
    };
    if (FParse::Param(FCommandLine::Get(), TEXT("LatchGuide")))
    {
        Guide = Door(500, 0, TEXT("PlayRelay:guide"));
        Guide->SetActorScale3D(FVector(.5));
        return;
    }
    Door(1100, 0, TEXT("PlayRelay:gate"));
    Door(1600, 0, TEXT("PlayRelay:exit"))->bLocked = true;
    Door(600, -200, TEXT("PlayRelay:hidden"))->SetActorHiddenInGame(true);
    Door(-500, 0, TEXT("PlayRelay:behind"));
    Door(600, 300, nullptr);
    if (FParse::Param(FCommandLine::Get(), TEXT("LatchLow")))
    {
        // On the floor and off to one side: leaves a level view well before it is within reach.
        auto* Gem = Door(500, 350, TEXT("PlayRelay:gem"));
        Gem->SetActorScale3D(FVector(.3));
        Gem->SetActorLocation(Pawn->GetActorLocation() + FVector(500, 350, -65));
        if (FParse::Param(FCommandLine::Get(), TEXT("LatchStiff")))
            PC->PlayerCameraManager->ViewPitchMin = -5;
    }
    if (FParse::Param(FCommandLine::Get(), TEXT("LatchHigh")))
    {
        // On a shelf: in view from afar, hidden from below and never within reach.
        const FVector Shelf = Pawn->GetActorLocation() + FVector(900, 60, 360);
        Door(0, 0, nullptr)->SetActorTransform(FTransform(FRotator::ZeroRotator, Shelf, FVector(.8, .8, .2)));
        Door(0, 0, TEXT("PlayRelay:prize"))
            ->SetActorTransform(FTransform(FRotator::ZeroRotator, Shelf + FVector(0, 0, 40), FVector(.3)));
    }
    UE_LOG(LogTemp, Display, TEXT("Latch: ready"));
}

void ALatchMode::Tick(float DeltaSeconds)
{
    Super::Tick(DeltaSeconds);
    TickBinding(DeltaSeconds);
    if (auto* PC = GetWorld()->GetFirstPlayerController(); Guide && PC && PC->GetPawn())
    {
        // Someone to follow, who keeps the same lead whatever the player's speed.
        const double Lead = PC->GetPawn()->GetActorLocation().X + 500;
        if (Lead > Guide->GetActorLocation().X)
            Guide->SetActorLocation(FVector(Lead, Guide->GetActorLocation().Y, Guide->GetActorLocation().Z));
    }
    if (GetWorld()->GetTimeSeconds() > 5 && FParse::Param(FCommandLine::Get(), TEXT("LatchTimedRun")))
    {
        UE_LOG(LogTemp, Display, TEXT("Latch: timed run completed"));
        FPlatformMisc::RequestExit(false);
        return;
    }
    auto* PC = GetWorld()->GetFirstPlayerController();
    if (PC && PC->GetPawn() && FParse::Param(FCommandLine::Get(), TEXT("LatchScene")))
    {
        // A scene that takes the controls for a second, a few steps into the room.
        const double Now = GetWorld()->GetTimeSeconds();
        const double X = PC->GetPawn()->GetActorLocation().X;
        if (SceneStart < 0)
            SceneStart = X;
        if (SceneEnd == 0 && X > SceneStart + 200)
        {
            SceneEnd = Now + 1;
            PC->SetIgnoreMoveInput(true);
            PC->SetIgnoreLookInput(true);
        }
        if (SceneEnd > 0 && Now > SceneEnd)
        {
            SceneEnd = -1;
            PC->SetIgnoreMoveInput(false);
            PC->SetIgnoreLookInput(false);
        }
    }
    if (PC)
        TickKeys(*PC);
    if (Shutter && PC && PC->GetPawn() && PC->GetPawn()->GetActorLocation().X > Shutter->X - 350)
        DropShutter();
    if (PC && PC->WasInputKeyJustPressed(EKeys::E))
        for (TActorIterator<ALatchDoor> Door(GetWorld()); Door; ++Door)
            if (Door->TryInteract(PC->GetPawn()))
                break;
}
