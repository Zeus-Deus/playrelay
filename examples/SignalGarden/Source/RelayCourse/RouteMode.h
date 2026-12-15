#pragma once

#include "CoreMinimal.h"
#include "GameFramework/DefaultPawn.h"
#include "GameFramework/GameModeBase.h"
#include "PlayRelayPawn.h"
#include "RouteMode.generated.h"

UCLASS()
class ARoutePilot final : public ADefaultPawn
{
    GENERATED_BODY()
public:
    explicit ARoutePilot(const FObjectInitializer& Initializer);
};

UCLASS()
class ARouteMode final : public AGameModeBase
{
    GENERATED_BODY()
public:
    ARouteMode();
    virtual void BeginPlay() override;
    virtual void Tick(float DeltaSeconds) override;
    virtual void EndPlay(const EEndPlayReason::Type Reason) override;
private:
    TUniquePtr<PlayRelay::FPawnWorld> Course;
    TUniquePtr<PlayRelay::FSession> Session;
    bool bOpen = false;
};
