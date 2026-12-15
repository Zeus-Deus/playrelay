using UnrealBuildTool;

public class RelayCourse : ModuleRules
{
    public RelayCourse(ReadOnlyTargetRules Target) : base(Target)
    {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        PrivateDependencyModuleNames.AddRange(new[] { "Core", "CoreUObject", "Engine", "InputCore", "PlayRelay" });
    }
}
