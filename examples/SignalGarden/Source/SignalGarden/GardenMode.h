#pragma once

#include "CoreMinimal.h"
#include "GameFramework/GameModeBase.h"
#include "Garden/Garden.h"
#include "GardenMode.generated.h"

class FGardenRuntime;
struct FGardenState;
class AGardenBoard;

UCLASS()
class AGardenMode final : public AGameModeBase
{
    GENERATED_BODY()
public:
    AGardenMode();
    virtual void BeginPlay() override;
    virtual void Tick(float DeltaSeconds) override;
    virtual void EndPlay(const EEndPlayReason::Type Reason) override;
    const Garden::World* State() const;
    bool AgentDriving() const;
    bool Connected() const;
    const FGardenState& GameStateView() const;
private:
    TSharedPtr<FGardenRuntime> Runtime;
    UPROPERTY() TObjectPtr<AGardenBoard> Board;
};
