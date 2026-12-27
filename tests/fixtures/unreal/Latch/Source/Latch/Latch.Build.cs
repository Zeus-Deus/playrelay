using UnrealBuildTool;

public class Latch : ModuleRules
{
    public Latch(ReadOnlyTargetRules Target) : base(Target)
    {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        PublicDependencyModuleNames.AddRange(new[] { "Core", "CoreUObject", "Engine", "InputCore" });
        PrivateDependencyModuleNames.AddRange(new[] { "NavigationSystem", "Slate", "SlateCore" });
        bool Relay = Target.Configuration != UnrealTargetConfiguration.Shipping &&
                     Target.Configuration != UnrealTargetConfiguration.Test &&
                     System.IO.File.Exists(System.IO.Path.Combine(ModuleDirectory, "..", "..", "Plugins",
                         "PlayRelay", "PlayRelay.uplugin"));
        PrivateDefinitions.Add("LATCH_WITH_RELAY=" + (Relay ? "1" : "0"));
        if (Relay)
            PrivateDependencyModuleNames.Add("PlayRelay");
    }
}
