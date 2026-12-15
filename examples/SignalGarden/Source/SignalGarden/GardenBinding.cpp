#include "GardenBinding.h"

#if WITH_PLAYRELAY
#if WITH_EDITOR
#include "AssetCompilingManager.h"
#endif
#include "Dom/JsonValue.h"

namespace
{
FString Id(int32 Index) { return UTF8_TO_TCHAR(Garden::id(Index)); }

PlayRelay::FObject Position(Garden::Point Point)
{
    auto Out = MakeShared<FJsonObject>();
    Out->SetNumberField(TEXT("x"), Point.x);
    Out->SetNumberField(TEXT("y"), Point.y);
    return Out;
}

FString Reason(const char* Code)
{
    if (!Code)
        return {};
    if (FCStringAnsi::Strcmp(Code, "out_of_reach") == 0)
        return TEXT("out_of_range");
    if (FCStringAnsi::Strcmp(Code, "invalid_target") == 0)
        return TEXT("unknown_target");
    return UTF8_TO_TCHAR(Code);
}

PlayRelay::FEvent Translate(Garden::Result Result)
{
    if (!Result.kind)
        return {};
    if (!Result.ok)
    {
        const FString Code = Reason(Result.kind);
        return PlayRelay::FEvent::Refuse(Code, Id(Result.target), Code == TEXT("menu_open") ? TEXT("map") : TEXT("courier"));
    }
    return {UTF8_TO_TCHAR(Result.kind), Id(Result.target), {}, TEXT("courier")};
}
}

void FGardenBinding::Register(PlayRelay::FSession& Session)
{
    auto Apply = [](IWorld& World, const FString& Action, const FString& Target) { return World.Act(Action, Target); };
    const bool bNavigation = Session.Register({TEXT("navigation"), 1,
        {{TEXT("approach"), TEXT("Path to a visible beacon or gate while the map is closed"), true}}, Apply});
    const bool bService = Session.Register({TEXT("garden"), 1,
        {{TEXT("interact"), TEXT("Stand in range. The gate requires all beacons. Use the open gate to continue."), true},
         {TEXT("menu"), TEXT("Toggle the route map. World controls are blocked while open."), false},
         {TEXT("restart"), TEXT("Start again with the map closed"), false}}, Apply});
    check(bNavigation && bService);
}

PlayRelay::FObject FGardenBinding::Observe() const
{
    const auto& Data = State.Data;
    auto View = MakeShared<FJsonObject>();
    View->SetStringField(TEXT("objective"), State.Objective());
    View->SetObjectField(TEXT("self"), Position(Data.pos));
    View->SetStringField(TEXT("goal"), Id(Data.goal));
    View->SetNumberField(TEXT("round"), Data.round);
    View->SetNumberField(TEXT("score"), Data.score);
    View->SetBoolField(TEXT("open"), Data.open);
    auto UI = MakeShared<FJsonObject>();
    UI->SetBoolField(TEXT("menu"), Data.menu);
    UI->SetStringField(TEXT("prompt"), State.Prompt());
    View->SetObjectField(TEXT("ui"), UI);
    TArray<TSharedPtr<FJsonValue>> Entities;
    for (int32 Index = 0; Index < Garden::TargetCount; ++Index)
    {
        auto Entity = Position(Data.targets[Index]);
        Entity->SetStringField(TEXT("id"), Id(Index));
        Entity->SetStringField(TEXT("label"), UTF8_TO_TCHAR(Garden::label(Index)));
        Entity->SetStringField(TEXT("kind"), Index == Garden::Gate ? TEXT("gate") : TEXT("beacon"));
        Entity->SetBoolField(TEXT("active"), Index == Garden::Gate ? Data.open : (Data.powered & (1 << Index)) != 0);
        Entity->SetBoolField(TEXT("in_range"), Garden::inReach(Data, Index));
        const auto Ready = Garden::canInteract(Data, Index);
        Entity->SetBoolField(TEXT("usable"), Ready.ok);
        if (!Ready.ok)
            Entity->SetStringField(TEXT("reason"), Reason(Ready.kind));
        Entities.Add(MakeShared<FJsonValueObject>(Entity));
    }
    View->SetArrayField(TEXT("entities"), MoveTemp(Entities));
    TArray<TSharedPtr<FJsonValue>> Obstacles;
    for (int32 Index = 0; Index < Data.count; ++Index)
    {
        const auto& Rect = Data.planters[Index];
        auto Bounds = Position({Rect.left, Rect.top});
        Bounds->SetNumberField(TEXT("width"), Rect.right - Rect.left);
        Bounds->SetNumberField(TEXT("height"), Rect.bottom - Rect.top);
        Obstacles.Add(MakeShared<FJsonValueObject>(Bounds));
    }
    View->SetArrayField(TEXT("obstacles"), MoveTemp(Obstacles));
    return View;
}

PlayRelay::FObject FGardenBinding::Inspect() const
{
    auto Report = MakeShared<FJsonObject>();
#if WITH_EDITOR
    Report->SetNumberField(TEXT("pending_assets"), FAssetCompilingManager::Get().GetNumRemainingAssets());
#endif
    const auto& Data = State.Data;
    Report->SetNumberField(TEXT("world_tick"), Data.tick);
    Report->SetNumberField(TEXT("seed"), Data.config.seed);
    Report->SetNumberField(TEXT("reach"), Data.config.reach);
    Report->SetNumberField(TEXT("arrival"), Data.config.arrival);
    Report->SetNumberField(TEXT("buttons"), Data.keys);
    Report->SetStringField(TEXT("focus"), Data.menu ? TEXT("map") : TEXT("courier"));
    Report->SetStringField(TEXT("digest"), FString::Printf(TEXT("%016llx"), static_cast<unsigned long long>(Garden::digest(Data))));
    if (Data.goal != Garden::NoTarget)
        Report->SetObjectField(TEXT("waypoint"), Position(Data.waypoint));
    return Report;
}

PlayRelay::FEvent FGardenBinding::Step(uint8 Buttons) { return Translate(State.Advance(Buttons)); }
void FGardenBinding::Cancel() { Garden::cancel(State.Data); }

bool FGardenBinding::Configure(const TMap<FString, int32>& Changes)
{
    auto Candidate = State.Data.config;
    for (const auto& Entry : Changes)
    {
        if (Entry.Value < 48 || Entry.Value > 140)
            return false;
        if (Entry.Key == TEXT("reach"))
            Candidate.reach = Entry.Value;
        else if (Entry.Key == TEXT("arrival"))
            Candidate.arrival = Entry.Value;
        else
            return false;
    }
    State.Data.config = Candidate;
    return true;
}

PlayRelay::FEvent FGardenBinding::Act(const FString& Name, const FString& Target)
{
    auto& Data = State.Data;
    if (Name == TEXT("menu"))
    {
        const auto Event = Garden::input(Data, Garden::Map);
        Garden::input(Data, 0);
        return Translate(Event);
    }
    if (Name == TEXT("restart"))
        return Translate(Garden::restart(Data));
    for (int32 Index = 0; Index < Garden::TargetCount; ++Index)
    {
        if (Target != Id(Index))
            continue;
        if (Name == TEXT("approach"))
            return Translate(Garden::approach(Data, Index));
        if (Name == TEXT("interact"))
            return Translate(Garden::interact(Data, Index));
    }
    return PlayRelay::FEvent::Refuse(TEXT("unknown_target"));
}
#endif
