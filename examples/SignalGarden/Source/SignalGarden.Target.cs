using UnrealBuildTool;

public class SignalGardenTarget : TargetRules
{
    public SignalGardenTarget(TargetInfo Target) : base(Target)
    {
        Type = TargetType.Game;
        DefaultBuildSettings = BuildSettingsVersion.Latest;
        IncludeOrderVersion = EngineIncludeOrderVersion.Latest;
        ExtraModuleNames.Add("SignalGarden");
    }
}
