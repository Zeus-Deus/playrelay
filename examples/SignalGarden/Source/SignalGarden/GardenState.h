#pragma once

#include "CoreMinimal.h"
#include "Garden/Garden.h"

struct FGardenState
{
    Garden::World Data{};
    explicit FGardenState(uint32 Seed);
    Garden::Result Advance(uint8 Keys);
    FString Objective() const;
    FString Prompt() const;
};
