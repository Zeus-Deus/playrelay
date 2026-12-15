#include "GardenBoard.h"

#include "Camera/CameraActor.h"
#include "Camera/CameraComponent.h"
#include "Components/DirectionalLightComponent.h"
#include "Components/InstancedStaticMeshComponent.h"
#include "Engine/DirectionalLight.h"
#include "Engine/StaticMesh.h"
#include "Engine/World.h"
#include "GameFramework/PlayerController.h"
#include "Materials/MaterialInstanceDynamic.h"

AGardenBoard::AGardenBoard()
{
    RootComponent = CreateDefaultSubobject<USceneComponent>(TEXT("Island"));
    Pilot = CreateDefaultSubobject<USceneComponent>(TEXT("Pilot"));
    Pilot->SetupAttachment(RootComponent);
}

FVector AGardenBoard::Space(double X, double Y, double Z)
{
    return FVector(450 - Y, X - 800, Z);
}

void AGardenBoard::Setup(APlayerController& Controller)
{
    auto* Camera = GetWorld()->SpawnActor<ACameraActor>();
    const FRotator Angle(-64, 0, 0);
    Camera->SetActorLocationAndRotation(-Angle.Vector() * 2400, Angle);
    auto* Lens = Camera->GetCameraComponent();
    Lens->SetProjectionMode(ECameraProjectionMode::Orthographic);
    Lens->SetOrthoWidth(1690);
    Lens->SetAutoCalculateOrthoPlanes(false);
    Lens->SetOrthoNearClipPlane(1);
    Lens->SetOrthoFarClipPlane(5000);
    Lens->SetAspectRatio(16.0f / 9.0f);
    Lens->SetConstraintAspectRatio(true);
    Controller.bAutoManageActiveCameraTarget = false;
    Controller.SetViewTarget(Camera);

    auto Sun = [&](FRotator Direction, FLinearColor Color, float Power, bool bShadow)
    {
        ADirectionalLight* Light = GetWorld()->SpawnActor<ADirectionalLight>();
        auto* Beam = CastChecked<UDirectionalLightComponent>(Light->GetLightComponent());
        Beam->SetMobility(EComponentMobility::Movable);
        Beam->SetIntensity(Power);
        Beam->SetForwardShadingPriority(bShadow ? 1 : 0);
        Beam->SetLightColor(Color);
        Beam->SetCastShadows(bShadow);
        Beam->SetDynamicShadowDistanceMovableLight(6000);
        Beam->SetLightSourceAngle(6);
        Light->SetActorRotation(Direction);
    };
    Sun(FRotator(-61, 124, 0), FLinearColor(1.0f, 0.9f, 0.74f), 2.5f, true);
    Sun(FRotator(-40, -40, 0), FLinearColor(0.68f, 0.86f, 1.0f), 1.9f, false);
    Shapes.Add(LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Cube.Cube")));
    Shapes.Add(LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Sphere.Sphere")));
    Shapes.Add(LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Cylinder.Cylinder")));
    const TCHAR* Palette[] = {
        TEXT("134D66"), TEXT("248D9E"), TEXT("87DCCC"), TEXT("133444"), TEXT("406872"),
        TEXT("CE8D44"), TEXT("D6B787"), TEXT("FFF0C8"), TEXT("11634F"), TEXT("229D70"),
        TEXT("68C768"), TEXT("D2EB6B"), TEXT("FFBB3A"), TEXT("F65834"), TEXT("FF78A2"),
        TEXT("50C8FF"), TEXT("A1FFDF")
    };
    static_assert(UE_ARRAY_COUNT(Palette) == Count);
    auto* Surface = LoadObject<UMaterialInterface>(nullptr, TEXT("/Engine/BasicShapes/BasicShapeMaterial.BasicShapeMaterial"));
    for (const TCHAR* Hex : Palette)
    {
        auto* Material = UMaterialInstanceDynamic::Create(Surface, this);
        Material->SetVectorParameterValue(TEXT("Color"), FLinearColor::FromSRGBColor(FColor::FromHex(Hex)));
        Colors.Add(Material);
    }
    Courier();
}

void AGardenBoard::Shape(EShape Mesh, EPalette Tint, double X, double Y, double Z,
                         double Width, double Height, double Depth, FRotator Rotation)
{
    const int32 Key = (bMakingPilot ? 1000 : 0) + Mesh * Count + Tint;
    auto& Batch = Batches.FindOrAdd(Key);
    if (!Batch)
    {
        Batch = NewObject<UInstancedStaticMeshComponent>(this);
        Batch->SetupAttachment(bMakingPilot ? Pilot.Get() : GetRootComponent());
        Batch->SetMobility(EComponentMobility::Movable);
        Batch->SetCollisionEnabled(ECollisionEnabled::NoCollision);
        Batch->SetGenerateOverlapEvents(false);
        Batch->SetStaticMesh(Shapes[Mesh]);
        Batch->SetMaterial(0, Colors[Tint]);
        Batch->SetCastShadow(Tint != Deep && Tint != Lagoon && Tint != Foam);
        AddInstanceComponent(Batch);
        Batch->RegisterComponent();
    }
    const FVector Origin = bMakingPilot ? FVector(-Y, X, Z) : Space(X, Y, Z);
    Batch->AddInstance(FTransform(Rotation, Origin, FVector(Height, Width, Depth) / 100));
}

void AGardenBoard::Courier()
{
    Pilot->SetRelativeScale3D(FVector(1.16));
    bMakingPilot = true;
    Shape(Disc, Ink, 0, 0, 6, 43, 43, 12);
    Shape(Orb, Coral, 0, 0, 19, 53, 49, 40);
    Shape(Orb, Ivory, 0, -2, 39, 61, 58, 46);
    Shape(Orb, Ink, 0, 12, 49, 53, 35, 29);
    for (int32 Sign : {-1, 1})
    {
        Shape(Orb, Glow, Sign * 9, 20, 61, 6, 8, 7);
        Shape(Orb, Honey, Sign * 28, 0, 40, 12, 20, 18);
        Shape(Orb, Coral, Sign * 26, 6, 17, 15, 20, 16);
    }
    Shape(Disc, Ink, 0, -12, 62, 4, 4, 18);
    Shape(Orb, Coral, 0, -12, 72, 12, 12, 12);
    bMakingPilot = false;
}

void AGardenBoard::Planter(Garden::Rect R, FRandomStream& Random)
{
    const double X = (R.left + R.right) / 2.0, Y = (R.top + R.bottom) / 2.0;
    const int32 W = R.right - R.left, H = R.bottom - R.top;
    Shape(Block, Ink, X, Y, 20, W, H, 36);
    Shape(Block, Trim, X, Y, 34, W + 2, H + 2, 7);
    Shape(Block, Spruce, X, Y, 43, W - 8, H - 8, 14);
    for (int32 I = 0; I < W * H / 400; ++I)
    {
        const int32 A = Random.RandRange(R.left + 14, R.right - 14);
        const int32 B = Random.RandRange(R.top + 14, R.bottom - 14);
        const int32 Size = Random.RandRange(24, 50);
        Shape(Orb, I % 3 == 0 ? Spruce : I % 3 == 1 ? Jade : Leaf, A, B, 48, 23, 30, Size,
              FRotator(Random.RandRange(-42, 42), Random.RandRange(0, 180), 15));
        if (I % 4 == 0)
        {
            Shape(Orb, I % 8 ? Rose : Honey, A, B, 56 + Size / 2, 16, 16, 12);
            Shape(Orb, Ivory, A, B, 61 + Size / 2, 7, 7, 5);
        }
    }
}

void AGardenBoard::Beacon(Garden::Point P, EPalette Tint, bool bOn)
{
    const int32 X = P.x, Y = P.y;
    Shape(Disc, Ink, X, Y, 4, 104, 104, 8);
    Shape(Disc, bOn ? Glow : Tint, X, Y, 10, 96, 96, 6);
    Shape(Disc, Slate, X, Y, 16, 78, 78, 8);
    Shape(Disc, Ink, X, Y, 34, 48, 48, 31);
    Shape(Disc, Honey, X, Y, 50, 60, 60, 7);
    Shape(Orb, bOn ? Glow : Tint, X, Y, bOn ? 88 : 67, 45, 45, bOn ? 63 : 40);
    for (int32 I = 0; I < 8; ++I)
    {
        const double A = I * PI / 4;
        Shape(Orb, bOn ? Glow : Trim, X + FMath::Cos(A) * 65, Y + FMath::Sin(A) * 65, 3, 10, 10, 4);
    }
}

void AGardenBoard::Build(const Garden::World& Data)
{
    for (auto& Pair : Batches)
        if (Pair.Key < 1000)
            Pair.Value->ClearInstances();
    FRandomStream Random(104);
    Shape(Block, Deep, 800, 450, -138, 4000, 4000, 50);
    for (int32 I = 0; I < 240; ++I)
    {
        const int32 X = Random.RandRange(-100, 1700), Y = Random.RandRange(-300, 950);
        Shape(Orb, I % 7 ? Lagoon : Foam, X, Y, -110, Random.RandRange(12, 45), 4, 3);
    }
    Shape(Block, Ink, 800, 480, -49, 1508, 732, 80);
    Shape(Block, Trim, 800, 480, -19, 1510, 734, 9);
    Shape(Block, Spruce, 800, 480, -9, 1496, 720, 16);
    for (int32 Y = 0; Y < 8; ++Y)
        for (int32 X = 0; X < 16; ++X)
            Shape(Block, Sand, 110 + X * 92, 175.5 + Y * 87, -4, 91, 86, 8);
    Shape(Block, Ivory, 800, 480, 0.5, 1460, 86, 1);
    Shape(Block, Ivory, 800, 479, 0.6, 90, 687, 1);
    Shape(Disc, Trim, 800, 480, 1, 190, 190, 2);
    Shape(Disc, Spruce, 800, 480, 2, 177, 177, 2);
    Shape(Disc, Jade, 800, 480, 3, 146, 146, 2);
    for (int32 I = 0; I < 12; ++I)
    {
        const double A = I * PI / 6;
        Shape(Disc, Honey, 800 + 80 * FMath::Sin(A), 480 + 80 * FMath::Cos(A), 4, 6, 6, 2);
    }
    for (int32 Y : {127, 833})
        for (int32 X = 72; X <= 1528; X += 56)
        {
            Shape(Disc, Trim, X, Y, 7, 17, 17, 21);
            Shape(Orb, Glow, X, Y, 19, 15, 15, 15);
        }
    for (int32 I = 0; I < Data.count; ++I)
        Planter(Data.planters[I], Random);
    Beacon(Data.targets[0], Sky, Data.powered & 1);
    Beacon(Data.targets[1], Rose, Data.powered & 2);
    Beacon(Data.targets[2], Honey, Data.powered & 4);
    const auto Gate = Data.targets[Garden::Gate];
    Shape(Disc, Ink, Gate.x, Gate.y, 3, 154, 154, 7);
    Shape(Disc, Data.powered == 7 ? Glow : Trim, Gate.x, Gate.y, 9, 134, 134, 5);
    for (int32 Sign : {-1, 1})
    {
        Shape(Block, Spruce, Gate.x + Sign * 54, Gate.y - 20, 58, 23, 40, 116);
        Shape(Block, Honey, Gate.x + Sign * 54, Gate.y - 20, 98, 29, 46, 9);
    }
    Shape(Block, Ink, Gate.x, Gate.y - 20, 122, 160, 51, 22);
    Shape(Block, Trim, Gate.x, Gate.y - 20, 136, 166, 56, 6);
    if (!Data.open)
        for (int32 I = -2; I <= 2; ++I)
            Shape(Block, Data.powered == 7 ? Glow : Slate, Gate.x + I * 17, Gate.y - 20, 56, 15, 10, 104);
}

void AGardenBoard::Present(const Garden::World& Data)
{
    const int32 Key = Data.round * 16 + Data.powered * 2 + Data.open;
    if (Key != Previous)
    {
        Build(Data);
        Previous = Key;
    }
    const double Bob = 3.0 * FMath::Sin(Data.tick * 0.09);
    Pilot->SetWorldLocation(Space(Data.pos.x, Data.pos.y, 9 + Bob));
}
