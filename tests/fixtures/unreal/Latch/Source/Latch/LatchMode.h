#pragma once

#include "CoreMinimal.h"
#include "Engine/StaticMeshActor.h"
#include "GameFramework/Character.h"
#include "GameFramework/GameModeBase.h"
#include "LatchMode.generated.h"

class FLatchBinding;

UCLASS()
class ALatchWalker : public ACharacter
{
    GENERATED_BODY()
public:
    ALatchWalker();
    void SetSprint(bool bFast);
    virtual void Tick(float DeltaSeconds) override;
};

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
    TSharedPtr<FLatchBinding> Binding;
    void TickBinding(float DeltaSeconds);
    virtual void EndPlay(const EEndPlayReason::Type Reason) override;
    void BuildRooms(const FVector& Start);
    TOptional<FVector> Shutter;
    void DropShutter();
    UPROPERTY()
    TObjectPtr<ALatchDoor> Guide;
    double SceneStart = -1, SceneEnd = 0;
    void StartKeys();
    void StopKeys();
    void TickKeys(APlayerController& PC);
    FDelegateHandle VaultHook;
    double PersonAt = -1, PersonSeen = 0;
};
