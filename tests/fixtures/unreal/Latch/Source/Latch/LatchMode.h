#pragma once

#include "CoreMinimal.h"
#include "Engine/StaticMeshActor.h"
#include "GameFramework/GameModeBase.h"
#include "LatchMode.generated.h"

UCLASS()
class ALatchDoor : public AStaticMeshActor
{
    GENERATED_BODY()
public:
    ALatchDoor();
    UFUNCTION(BlueprintCallable)
    bool TryInteract(APawn* Player);
    bool bLocked = false;
    TFunction<bool(APawn&)> OnUse;
};

UCLASS()
class ALatchMode : public AGameModeBase
{
    GENERATED_BODY()
public:
    ALatchMode();
    virtual void BeginPlay() override;
    virtual void Tick(float DeltaSeconds) override;

private:
    void BuildRooms(const FVector& Start);
    TOptional<FVector> Shutter;
    void DropShutter();
};
