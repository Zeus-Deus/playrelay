#pragma once

#include "PlayRelayPawn.h"

namespace PlayRelay
{
TArray<FPawnTarget> DiscoverTargets(APawn& Pawn);
bool VisibleHit(const APawn& Pawn, const FVector& Point, FHitResult& Hit);
}
