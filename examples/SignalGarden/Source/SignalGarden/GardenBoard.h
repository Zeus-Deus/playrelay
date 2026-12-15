#pragma once

#include "CoreMinimal.h"
#include "GameFramework/Actor.h"
#include "Garden/Garden.h"
#include "GardenBoard.generated.h"

class UInstancedStaticMeshComponent;
class UMaterialInstanceDynamic;

UCLASS()
class AGardenBoard final : public AActor
{
    GENERATED_BODY()
public:
    AGardenBoard();
    void Setup(APlayerController& Controller);
    void Present(const Garden::World& Data);
    static FVector Space(double X, double Y, double Z);

private:
    enum EShape { Block, Orb, Disc };
    enum EPalette { Deep, Lagoon, Foam, Ink, Slate, Trim, Sand, Ivory, Spruce, Jade, Leaf, Lime,
                    Honey, Coral, Rose, Sky, Glow, Count };
    void Shape(EShape Mesh, EPalette Tint, double X, double Y, double Z,
               double Width, double Height, double Depth, FRotator Rotation = FRotator::ZeroRotator);
    void Build(const Garden::World& Data);
    void Planter(Garden::Rect Rect, FRandomStream& Random);
    void Beacon(Garden::Point Point, EPalette Color, bool bOn);
    void Courier();

    UPROPERTY() TArray<TObjectPtr<UStaticMesh>> Shapes;
    UPROPERTY() TArray<TObjectPtr<UMaterialInstanceDynamic>> Colors;
    UPROPERTY() TMap<int32, TObjectPtr<UInstancedStaticMeshComponent>> Batches;
    UPROPERTY() TObjectPtr<USceneComponent> Pilot;
    bool bMakingPilot = false;
    int32 Previous = -1;
};
