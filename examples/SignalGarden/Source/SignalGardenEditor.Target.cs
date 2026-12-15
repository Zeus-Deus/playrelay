using UnrealBuildTool;

public class SignalGardenEditorTarget : TargetRules
{
    public SignalGardenEditorTarget(TargetInfo Target) : base(Target)
    {
        Type = TargetType.Editor;
        DefaultBuildSettings = BuildSettingsVersion.Latest;
        IncludeOrderVersion = EngineIncludeOrderVersion.Latest;
        ExtraModuleNames.Add("SignalGarden");
    }
}
