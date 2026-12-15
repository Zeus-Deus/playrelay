#include "RouteMode.h"

#include "Components/DirectionalLightComponent.h"
#include "Components/StaticMeshComponent.h"
#include "Engine/DirectionalLight.h"
#include "Engine/StaticMesh.h"
#include "Engine/StaticMeshActor.h"
#include "Engine/World.h"
#include "GameFramework/DefaultPawn.h"
#include "GameFramework/FloatingPawnMovement.h"
#include "GameFramework/PlayerController.h"
#include "InputCoreTypes.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "Misc/CommandLine.h"
#include "Modules/ModuleManager.h"

IMPLEMENT_MODULE(FDefaultModuleImpl, RelayCourse)

ARoutePilot::ARoutePilot(const FObjectInitializer& Initializer) : Super(Initializer)
{
    bAddDefaultMovementBindings = false;
}

static AActor* BuildCourse(UWorld& World, const FVector& Origin)
{
    auto* Light = World.SpawnActor<ADirectionalLight>();
    Light->GetLightComponent()->SetMobility(EComponentMobility::Movable);
    Light->GetLightComponent()->SetIntensity(5);
    Light->SetActorRotation(FRotator(-48, -32, 0));
    auto* Mesh = LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Cube.Cube"));
    auto* Material = LoadObject<UMaterialInterface>(nullptr, TEXT("/Engine/BasicShapes/BasicShapeMaterial.BasicShapeMaterial"));
    auto Box = [&](FVector Point, FVector Scale, FLinearColor Color)
    {
        auto* Part = World.SpawnActor<AStaticMeshActor>();
        auto* Component = Part->GetStaticMeshComponent();
        Component->SetMobility(EComponentMobility::Movable);
        Component->SetCollisionEnabled(ECollisionEnabled::NoCollision);
        Component->SetStaticMesh(Mesh);
        auto* Surface = UMaterialInstanceDynamic::Create(Material, Part);
        Surface->SetVectorParameterValue(TEXT("Color"), Color);
        Component->SetMaterial(0, Surface);
        Part->SetActorScale3D(Scale);
        Part->SetActorLocation(Origin + Point);
        return Part;
    };
    const FLinearColor Teal(0.06f, 0.62f, 0.55f);
    const FLinearColor Yellow(0.97f, 0.52f, 0.05f);
    Box(FVector(520, 0, -135), FVector(18, 8, 0.5), FLinearColor(0.13f, 0.19f, 0.24f));
    for (int32 Side : {-1, 1})
    {
        Box(FVector(520, Side * 380, -95), FVector(18, 0.15, 0.5), Teal);
        Box(FVector(1000, 120 + Side * 120, 25), FVector(0.4, 0.35, 2.7), Teal);
        for (int32 Step = 0; Step < 10; ++Step)
            Box(FVector(40 + Step * 100, Side * 270, -108), FVector(0.6, 0.1, 0.02), Yellow);
    }
    Box(FVector(1000, 120, 145), FVector(0.4, 2.6, 0.3), Yellow);
    auto* Gate = Box(FVector(1000, 120, 0), FVector(0.12, 2.1, 2.2), Yellow);
    Gate->GetStaticMeshComponent()->SetCollisionEnabled(ECollisionEnabled::QueryAndPhysics);
    return Gate;
}

ARouteMode::ARouteMode()
{
    PrimaryActorTick.bCanEverTick = true;
    PrimaryActorTick.bStartWithTickEnabled = true;
    DefaultPawnClass = ARoutePilot::StaticClass();
}

void ARouteMode::BeginPlay()
{
    Super::BeginPlay();
    FString Ticket;
    if (!FParse::Value(FCommandLine::Get(), TEXT("PlayRelay="), Ticket))
        return;
    APlayerController* PC = GetWorld()->GetFirstPlayerController();
    APawn* Pawn = PC ? PC->GetPawn() : nullptr;
    auto* Movement = Pawn ? Cast<UFloatingPawnMovement>(Pawn->GetMovementComponent()) : nullptr;
    if (!Movement)
        return;
    Movement->MaxSpeed = 360;
    const FVector Origin = Pawn->GetActorLocation();
    PC->SetControlRotation(FRotator::ZeroRotator);
    auto* Gate = BuildCourse(*GetWorld(), Origin);
    Course = MakeUnique<PlayRelay::FPawnWorld>(*Pawn);
    Course->Objective = [this]() { return bOpen ? TEXT("Open") : TEXT("Open the gate"); };
    Course->Brake = [](APawn& Actor) { Actor.GetMovementComponent()->StopMovementImmediately(); };
    Course->Add({TEXT("gate"), TEXT("Departure gate"), Gate, 90.0,
                 [](const APawn&, const AActor&) { return true; },
                 [this](APawn&, AActor& Door)
                 {
                     Door.SetActorEnableCollision(false);
                     Door.SetActorHiddenInGame(true);
                     bOpen = true;
                     return PlayRelay::FEvent{TEXT("opened"), TEXT("gate"), {}, TEXT("course")};
                 }});
    Course->Add({TEXT("hidden"), TEXT("Unseen switch"), Gate, 90.0,
                 [](const APawn&, const AActor&) { return false; },
                 [](APawn&, AActor&) { return PlayRelay::FEvent::Refuse(TEXT("hidden")); }});
    Session = MakeUnique<PlayRelay::FSession>(TEXT("Pawn Course"), *Course);
    Session->Register(Course->Movement());
    Session->Connect(Ticket);
}

void ARouteMode::Tick(float DeltaSeconds)
{
    Super::Tick(DeltaSeconds);
    if (!Session)
        return;
    uint8 Buttons = 0;
    APlayerController* PC = GetWorld()->GetFirstPlayerController();
    if (PC)
    {
        if (PC->IsInputKeyDown(EKeys::W)) Buttons |= PlayRelay::Up;
        if (PC->IsInputKeyDown(EKeys::S)) Buttons |= PlayRelay::Down;
        if (PC->IsInputKeyDown(EKeys::A)) Buttons |= PlayRelay::Left;
        if (PC->IsInputKeyDown(EKeys::D)) Buttons |= PlayRelay::Right;
        if (PC->IsInputKeyDown(EKeys::E)) Buttons |= PlayRelay::Interact;
    }
    Session->Tick(DeltaSeconds, Buttons, PC && PC->WasInputKeyJustPressed(EKeys::Tab));
    if (!Session->IsConnected() && FParse::Param(FCommandLine::Get(), TEXT("GardenExitOnDisconnect")))
        FPlatformMisc::RequestExit(false);
}

void ARouteMode::EndPlay(const EEndPlayReason::Type Reason)
{
    Session.Reset();
    Course.Reset();
    Super::EndPlay(Reason);
}
