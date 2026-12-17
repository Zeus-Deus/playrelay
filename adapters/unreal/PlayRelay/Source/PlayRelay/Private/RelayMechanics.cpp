#include "RelayMechanics.h"

#include "Dom/JsonValue.h"
#include "Misc/EngineVersion.h"

namespace PlayRelay
{
static bool IsId(const FString& Id)
{
    if (Id.IsEmpty() || Id.Len() > 64)
        return false;
    for (TCHAR Ch : Id)
        if (Ch > 127 || (!FChar::IsAlnum(Ch) && Ch != '_' && Ch != '-' && Ch != '.' && Ch != ':'))
            return false;
    return true;
}

bool FMechanics::Register(FMechanic Mechanic)
{
    if (!IsId(Mechanic.Id) || !Mechanic.Invoke || Mechanic.Version <= 0 || Mechanic.Actions.IsEmpty())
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
        if (!IsId(Action.Name) || Action.Precondition.IsEmpty() || Names.Contains(Action.Name))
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

FEvent FMechanics::Invoke(IWorld& World, const FString& Name, const FString& Target) const
{
    for (const FMechanic& Plugin : Plugins)
    {
        for (const FAction& Action : Plugin.Actions)
        {
            if (Action.Name == Name)
            {
                if (Target.IsEmpty() == Action.bTarget)
                    return FEvent::Refuse(TEXT("invalid_target"));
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
    Info->SetStringField(TEXT("adapter_release"), TEXT("0.3.1"));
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
            Actions.Add(MakeShared<FJsonValueObject>(Entry));
        }
    }
    Info->SetArrayField(TEXT("actions"), MoveTemp(Actions));
    return Info;
}
}
