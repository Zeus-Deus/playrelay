#include "LatchMode.h"

#include "Components/BoxComponent.h"
#include "Components/PointLightComponent.h"
#include "Components/StaticMeshComponent.h"
#include "Engine/PointLight.h"
#include "Engine/StaticMesh.h"
#include "Engine/World.h"
#include "GameFramework/Pawn.h"
#include "GameFramework/PawnMovementComponent.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "Misc/CommandLine.h"
#include "NavMesh/NavMeshBoundsVolume.h"
#include "NavigationSystem.h"

namespace
{
AStaticMeshActor* Box(UWorld& World, FVector Point, FVector Size, FLinearColor Color, bool bDoor = false)
{
    auto* Part = bDoor ? World.SpawnActor<ALatchDoor>() : World.SpawnActor<AStaticMeshActor>();
    auto* Mesh = Part->GetStaticMeshComponent();
    Mesh->SetMobility(EComponentMobility::Movable);
    Mesh->SetStaticMesh(LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Cube.Cube")));
    auto* Paint = Mesh->CreateDynamicMaterialInstance(0);
    if (Paint)
        Paint->SetVectorParameterValue(TEXT("Color"), Color);
    Part->SetActorScale3D(Size / 100);
    Part->SetActorLocation(Point);
    return Part;
}

ALatchDoor* Console(UWorld& World, FVector Point, FName Tag, FName Kind)
{
    auto* Button = CastChecked<ALatchDoor>(Box(World, Point, FVector(45, 70, 120), FLinearColor(0, .7, .6), true));
    Button->Tags = {Tag, Kind};
    return Button;
}
}

void ALatchMode::DropShutter()
{
    auto* Door = CastChecked<ALatchDoor>(Box(*GetWorld(), *Shutter, {30, 320, 210}, FLinearColor(.8, .15, .12), true));
    Door->Tags = {TEXT("PlayRelay:shutter"), TEXT("PlayRelayKind:door"), TEXT("PlayRelayLink:gate")};
    Shutter.Reset();
}

void ALatchMode::BuildRooms(const FVector& Start)
{
    UWorld& World = *GetWorld();
    const FLinearColor Slate(.11, .16, .22);
    const FLinearColor Brass(.95, .44, .06);
    const FVector Landing = Start + FVector(1950, 0, 500);
    if (FParse::Param(FCommandLine::Get(), TEXT("LatchShutter")))
        Shutter = Start + FVector(600, 0, 0);
    for (const FVector& Center : {Start + FVector(320, 0, 0), Start + FVector(1450, 0, 0), Landing + FVector(250, 0, 0)})
    {
        auto* Light = World.SpawnActor<APointLight>();
        Light->GetLightComponent()->SetMobility(EComponentMobility::Movable);
        Light->GetLightComponent()->SetIntensity(5000);
        Light->SetActorLocation(Center + FVector(0, 0, 240));
    }
    // Two lower rooms, one upstairs. A low inspection slot permits sight but not passage.
    Box(World, Start + FVector(1050, 0, -110), {2700, 1400, 40}, Slate);
    Box(World, Landing + FVector(350, 0, -110), {1200, 1000, 40}, Slate);
    for (int Side : {-1, 1})
    {
        Box(World, Start + FVector(1050, Side * 700, 50), {2700, 40, 300}, Slate);
        Box(World, Landing + FVector(350, Side * 500, 50), {1200, 40, 300}, Slate);
    }
    Box(World, Start + FVector(-300, 0, 50), {40, 1400, 300}, Slate);
    Box(World, Start + FVector(2400, 0, 50), {40, 1400, 300}, Slate);
    Box(World, Landing + FVector(950, 0, 50), {40, 1000, 300}, Slate);
    Box(World, Start + FVector(900, -420, 50), {40, 560, 300}, Slate);
    Box(World, Start + FVector(900, 420, -55), {40, 560, 80}, Slate);
    Box(World, Start + FVector(900, 420, 115), {40, 560, 170}, Slate);
    // The pawn must steer around the divider, not just into the visible panel.
    Box(World, Start + FVector(1210, 0, -55), {60, 230, 80}, Brass);
    auto* Gate = CastChecked<ALatchDoor>(Box(World, Start + FVector(900, 0, 0), {35, 280, 200}, Brass, true));
    Gate->Tags = {TEXT("PlayRelay:gate"), TEXT("PlayRelayKind:door"), TEXT("PlayRelayLink:call"),
                  TEXT("PlayRelayLink:panel")};
    auto* Panel = Console(World, Start + FVector(1650, 0, 0), TEXT("PlayRelay:panel"), TEXT("PlayRelayKind:switch"));
    auto* Lift = Console(World, Start + FVector(2200, 400, 0), TEXT("PlayRelay:call"), TEXT("PlayRelayKind:lift"));
    Lift->Tags.Add(TEXT("PlayRelayLink:exit"));
    Lift->bLocked = true;
    Panel->OnUse = [Panel, WeakLift = TWeakObjectPtr<ALatchDoor>(Lift)](APawn&)
    {
        auto* Car = WeakLift.Get();
        if (!Car || !Car->bLocked)
            return false;
        Car->Tags[0] = TEXT("PlayRelay:lift");
        Car->bLocked = false;
        Panel->Destroy();
        UE_LOG(LogTemp, Display, TEXT("Latch: powered"));
        return true;
    };
    Lift->OnUse = [Lift, Landing](APawn& Player)
    {
        if (Lift->bLocked || !Player.TeleportTo(Landing, Player.GetActorRotation()))
            return false;
        Player.GetMovementComponent()->StopMovementImmediately();
        Lift->bLocked = true;
        Console(*Player.GetWorld(), Landing + FVector(700, 0, 0), TEXT("PlayRelay:exit"), TEXT("PlayRelayKind:door"));
        UE_LOG(LogTemp, Display, TEXT("Latch: upstairs"));
        return true;
    };

    auto* Bounds = World.SpawnActor<ANavMeshBoundsVolume>();
    auto* Region = NewObject<UBoxComponent>(Bounds);
    Region->SetCollisionEnabled(ECollisionEnabled::NoCollision);
    Region->InitBoxExtent({2000, 850, 600});
    Region->SetWorldLocation(Start + FVector(1300, 0, 250));
    Region->RegisterComponent();
    if (auto* Navigation = FNavigationSystem::GetCurrent<UNavigationSystemV1>(&World))
        Navigation->OnNavigationBoundsUpdated(Bounds);
    UE_LOG(LogTemp, Display, TEXT("Latch: rooms ready"));
}
