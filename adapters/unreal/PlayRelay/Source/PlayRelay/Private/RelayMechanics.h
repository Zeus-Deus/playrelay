#pragma once

#include "PlayRelay.h"

namespace PlayRelay
{
bool IsRelayId(const FString& Id);

class FMechanics
{
public:
    bool Register(FMechanic Mechanic);
    bool Remove(const FString& Id);
    FEvent Invoke(IWorld& World, const FString& Action, const FString& Target) const;
    bool Has(const FString& Action) const;
    FObject Describe(const FString& Game, int32 Rate) const;

private:
    TArray<FMechanic> Plugins;
};
}
