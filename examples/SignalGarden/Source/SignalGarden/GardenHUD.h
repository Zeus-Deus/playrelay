#pragma once

#include "CoreMinimal.h"
#include "GameFramework/HUD.h"
#include "GardenHUD.generated.h"

UCLASS()
class AGardenHUD final : public AHUD
{
    GENERATED_BODY()
public:
    virtual void DrawHUD() override;
};
