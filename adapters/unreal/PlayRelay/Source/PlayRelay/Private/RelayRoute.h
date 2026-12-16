#pragma once

#include "CoreMinimal.h"
#include "NavigationData.h"

namespace PlayRelay
{
// Select steering points only. Never replace the player's controller or invoke a traversal.
class FPawnRoute
{
public:
    bool Next(APawn& Pawn, const FVector& Destination, double Reach, FVector& Point);
    void Reset();
    int32 Paths = 0;
    int32 Turns = 0;

private:
    FNavPathSharedPtr Path;
    FVector PlannedFor = FVector::ZeroVector;
    int32 Corner = 0;
    int32 RetryIn = 0;
};
}