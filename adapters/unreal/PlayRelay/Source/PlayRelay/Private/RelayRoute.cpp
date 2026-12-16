#include "RelayRoute.h"

#include "GameFramework/Pawn.h"
#include "NavigationSystem.h"

namespace PlayRelay
{
void FPawnRoute::Reset()
{
    Path.Reset();
    RetryIn = 0;
}

bool FPawnRoute::Next(APawn& Pawn, const FVector& Destination, double Reach, FVector& Point)
{
    auto* Nav = FNavigationSystem::GetCurrent<UNavigationSystemV1>(Pawn.GetWorld());
    if (!Nav || Nav->GetNavigationBounds().IsEmpty())
    {
        Point = Destination;
        return true;
    }
    const FVector Origin = Pawn.GetActorLocation();
    if (!Path || !Path->IsValid() || !Destination.Equals(PlannedFor, 35))
    {
        if (RetryIn > 0)
        {
            --RetryIn;
            return false;
        }
        // A door may be opening or its navigation tiles still rebuilding. Hold, never
        // steer down a partial path or through the obstruction while waiting for them.
        RetryIn = 11;
        Path.Reset();
        const auto& Agent = Pawn.GetNavAgentPropertiesRef();
        const auto* Data = Nav->GetNavDataForProps(Agent, Origin);
        FNavLocation From, To;
        const FVector Near = Destination + (Origin - Destination).GetSafeNormal2D() * (Reach * .7);
        if (!Data || !Nav->ProjectPointToNavigation(Origin, From, FVector(65, 65, 175), Data) ||
            !Nav->ProjectPointToNavigation(Near, To, FVector(85, 85, 175), Data) ||
            FVector::Dist2D(To.Location, Destination) > Reach)
            return false;
        FPathFindingQuery Query(&Pawn, *Data, From.Location, To.Location);
        Query.SetAllowPartialPaths(false);
        const auto Result = Nav->FindPathSync(Agent, Query);
        if (!Result.IsSuccessful() || !Result.Path || !Result.Path->IsValid() ||
            Result.IsPartial() || Result.Path->ContainsAnyCustomLink())
            return false;
        Path = Result.Path;
        ++Paths;
        RetryIn = 0;
        Corner = 1;
        PlannedFor = Destination;
    }
    const auto& Points = Path->GetPathPoints();
    while (Corner + 1 < Points.Num() && FVector::Dist2D(Origin, Points[Corner].Location) < 20)
    {
        ++Corner;
        ++Turns;
    }
    if (!Points.IsValidIndex(Corner))
        return false;
    Point = Points[Corner].Location;
    return true;
}
}