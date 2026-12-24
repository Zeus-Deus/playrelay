#pragma once

#include "PlayRelayPawn.h"

namespace PlayRelay
{
TArray<FPawnTarget> DiscoverTargets(APawn& Pawn);
bool VisibleHit(const APawn& Pawn, const FVector& Point, FHitResult& Hit);
// In frame with nothing at all in between. A hill hides a place too, although it is no mesh.
bool ClearSight(const APawn& Pawn, const FVector& Point);
}
