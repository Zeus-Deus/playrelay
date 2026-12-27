using UnrealBuildTool;

public class PlayRelay : ModuleRules
{
    public PlayRelay(ReadOnlyTargetRules Target) : base(Target)
    {
        if (Target.Configuration == UnrealTargetConfiguration.Shipping ||
            Target.Configuration == UnrealTargetConfiguration.Test)
            throw new BuildException("PlayRelay is not a retail dependency.");

        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        PublicDependencyModuleNames.AddRange(new[] { "Core", "CoreUObject", "Json" });
        PrivateDependencyModuleNames.AddRange(new[] {
            "Engine", "ApplicationCore", "NavigationSystem", "InputCore", "Sockets", "Slate", "SlateCore", "RHI", "RenderCore", "ImageCore", "ImageWrapper"
        });
    }
}
