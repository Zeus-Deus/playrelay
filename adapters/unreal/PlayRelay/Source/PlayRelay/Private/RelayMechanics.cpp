#include "RelayMechanics.h"

#include "Dom/JsonValue.h"
#include "Misc/EngineVersion.h"

namespace PlayRelay
{
bool IsRelayId(const FString& Id)
{
    if (Id.IsEmpty() || Id.Len() > 64)
        return false;
    for (TCHAR Ch : Id)
        if (Ch > 127 || (!FChar::IsAlnum(Ch) && Ch != '_' && Ch != '-' && Ch != '.' && Ch != ':'))
            return false;
    return true;
}

static bool ValidAction(const FAction& Action)
{
    const FString& Kind = Action.TargetKind;
    if (!IsRelayId(Action.Name) || Action.Precondition.IsEmpty() ||
        (!Action.Completion.IsEmpty() && !IsRelayId(Action.Completion)))
        return false;
    if (!Kind.IsEmpty() && Action.bTarget != (Kind != TEXT("none")))
        return false;
    if (!Kind.IsEmpty() && Kind != TEXT("none") && Kind != TEXT("entity") &&
        Kind != TEXT("choice") && Kind != TEXT("route"))
        return false;
    if (Kind != TEXT("choice"))
        return Action.Choices.IsEmpty();
    if (Action.Choices.IsEmpty() || Action.Choices.Num() > 32)
        return false;
    TSet<FString> Unique;
    for (const FString& Choice : Action.Choices)
    {
        if (!IsRelayId(Choice) || Unique.Contains(Choice))
            return false;
        Unique.Add(Choice);
    }
    return true;
}

static bool Offered(const FJsonObject& View, const TCHAR* Field, const FString& Target)
{
    const TArray<TSharedPtr<FJsonValue>>* Items;
    if (!View.TryGetArrayField(Field, Items))
        return false;
    bool bFound = false;
    for (const auto& Item : *Items)
    {
        const TSharedPtr<FJsonObject>* Object;
        FString Id;
        if (Item && Item->TryGetObject(Object) && (*Object)->TryGetStringField(TEXT("id"), Id) && Id == Target)
        {
            if (bFound)
                return false;
            bFound = true;
        }
    }
    return bFound;
}

bool FMechanics::Register(FMechanic Mechanic)
{
    if (!IsRelayId(Mechanic.Id) || !Mechanic.Invoke || Mechanic.Version <= 0 || Mechanic.Actions.IsEmpty())
        return false;
    TSet<FString> Names;
    for (const FMechanic& Plugin : Plugins)
    {
        if (Plugin.Id == Mechanic.Id)
            return false;
        for (const FAction& Action : Plugin.Actions)
            Names.Add(Action.Name);
    }
    for (const FAction& Action : Mechanic.Actions)
    {
        if (!ValidAction(Action) || Names.Contains(Action.Name))
            return false;
        Names.Add(Action.Name);
    }
    Plugins.Add(MoveTemp(Mechanic));
    return true;
}

bool FMechanics::Remove(const FString& Id)
{
    return Plugins.RemoveAll([&](const FMechanic& M) { return M.Id == Id; }) != 0;
}

bool FMechanics::Has(const FString& Name) const
{
    return Plugins.ContainsByPredicate([&](const FMechanic& Plugin)
        { return Plugin.Actions.ContainsByPredicate([&](const FAction& Action) { return Action.Name == Name; }); });
}

FEvent FMechanics::Invoke(IWorld& World, const FString& Name, const FString& Target) const
{
    for (const FMechanic& Plugin : Plugins)
    {
        for (const FAction& Action : Plugin.Actions)
        {
            if (Action.Name == Name)
            {
                if (Target.IsEmpty() == Action.bTarget || (Action.bTarget && !IsRelayId(Target)) ||
                    (Action.TargetKind == TEXT("choice") && !Action.Choices.Contains(Target)))
                    return FEvent::Refuse(TEXT("invalid_target"));
                if (Action.TargetKind == TEXT("entity") || Action.TargetKind == TEXT("route"))
                {
                    const TCHAR* Field = Action.TargetKind == TEXT("route") ? TEXT("routes") : TEXT("entities");
                    if (!Offered(*World.Observe(), Field, Target))
                        return FEvent::Refuse(TEXT("unknown_target"));
                }
                return Plugin.Invoke(World, Name, Target);
            }
        }
    }
    return FEvent::Refuse(TEXT("unknown_action"));
}

FObject FMechanics::Describe(const FString& Game, int32 Rate) const
{
    auto Info = MakeShared<FJsonObject>();
    Info->SetStringField(TEXT("game"), Game);
    Info->SetStringField(TEXT("adapter_release"), TEXT("0.9.0"));
    Info->SetStringField(TEXT("engine"), TEXT("Unreal ") + FEngineVersion::Current().ToString(EVersionComponent::Patch));
    Info->SetNumberField(TEXT("rate"), Rate);
    TArray<TSharedPtr<FJsonValue>> Actions;
    for (const FMechanic& Plugin : Plugins)
    {
        for (const FAction& Action : Plugin.Actions)
        {
            auto Entry = MakeShared<FJsonObject>();
            Entry->SetStringField(TEXT("mechanic"), Plugin.Id);
            Entry->SetNumberField(TEXT("version"), Plugin.Version);
            Entry->SetStringField(TEXT("permission"), TEXT("player"));
            Entry->SetStringField(TEXT("name"), Action.Name);
            Entry->SetBoolField(TEXT("target"), Action.bTarget);
            Entry->SetStringField(TEXT("precondition"), Action.Precondition);
            if (!Action.TargetKind.IsEmpty())
                Entry->SetStringField(TEXT("target_kind"), Action.TargetKind);
            if (!Action.Choices.IsEmpty())
            {
                TArray<TSharedPtr<FJsonValue>> Choices;
                for (const FString& Choice : Action.Choices)
                    Choices.Add(MakeShared<FJsonValueString>(Choice));
                Entry->SetArrayField(TEXT("choices"), MoveTemp(Choices));
            }
            if (!Action.Completion.IsEmpty())
                Entry->SetStringField(TEXT("completion"), Action.Completion);
            Actions.Add(MakeShared<FJsonValueObject>(Entry));
        }
    }
    Info->SetArrayField(TEXT("actions"), MoveTemp(Actions));
    return Info;
}
}
