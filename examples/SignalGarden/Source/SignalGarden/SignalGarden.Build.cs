using UnrealBuildTool;

public class SignalGarden : ModuleRules
{
    public SignalGarden(ReadOnlyTargetRules Target) : base(Target)
    {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        PublicDependencyModuleNames.AddRange(new[] { "Core", "CoreUObject", "Engine", "InputCore" });
        bool Relay = Target.Configuration != UnrealTargetConfiguration.Shipping &&
                     Target.Configuration != UnrealTargetConfiguration.Test &&
                     (Target.Platform == UnrealTargetPlatform.Linux ||
                      Target.Platform == UnrealTargetPlatform.Win64 ||
                      Target.Platform == UnrealTargetPlatform.Mac);
        PrivateDefinitions.Add("WITH_PLAYRELAY=" + (Relay ? "1" : "0"));
        if (Relay)
            PrivateDependencyModuleNames.AddRange(new[] { "PlayRelay", "Json" });
    }
}
