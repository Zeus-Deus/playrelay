#include "GardenState.h"

FGardenState::FGardenState(uint32 Seed)
{
    Garden::start(Data, {Seed});
}

Garden::Result FGardenState::Advance(uint8 Keys)
{
    Garden::Result Input{true, nullptr, Garden::NoTarget};
    if (Keys != Data.keys)
        Input = Garden::input(Data, Keys);
    const auto Motion = Garden::step(Data);
    return Input.kind ? Input : Motion;
}

FString FGardenState::Objective() const
{
    if (Data.menu)
        return TEXT("Close the map to continue");
    if (Data.open)
        return Data.round == Garden::Rounds ? TEXT("Garden restored! Play again at the gate") : TEXT("Leave through the gate");
    if (Data.powered == 7)
        return TEXT("Open the departure gate");
    return TEXT("Light all three beacons");
}

FString FGardenState::Prompt() const
{
    const int32 Target = Garden::nearest(Data);
    if (!Garden::inReach(Data, Target) || Data.menu)
        return {};
    if (Target == Garden::Gate)
    {
        if (Data.open)
            return Data.round == Garden::Rounds ? TEXT("E   Play again") : TEXT("E   Next garden");
        return Data.powered == 7 ? TEXT("E   Open gate") : TEXT("Gate needs 3 beacons");
    }
    if ((Data.powered >> Target) & 1)
        return TEXT("Beacon online");
    return FString(TEXT("E   Light ")) + UTF8_TO_TCHAR(Garden::label(Target));
}
