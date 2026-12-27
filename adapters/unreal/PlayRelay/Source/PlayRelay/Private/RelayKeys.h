#pragma once

#include "InputCoreTypes.h"
#include "PlayRelay.h"

namespace PlayRelay
{
class FPerson;

/** Notices when the player is back on the ground, so that a next move can start right then. */
class FFeet
{
    int32 Airborne = 0;

public:
    FEvent Step();
};

/**
 * The agent's fingers on the game's own keys and buttons. Everything a player can press, nothing a player can't:
 * no console, no engine debug bindings, no seat controls. Works for any game with a local player controller.
 */
class FHands
{
public:
    static constexpr int32 MaxHeld = 8;

    ~FHands();
    static bool IsAvailable();
    /** Empty when the name is a key this player may use. */
    static FString Find(const FString& Name, FKey& Key);
    /** Which keys the game listens to, as far as the engine knows. A game that polls keys is not listed. */
    static void Describe(FJsonObject& Info);

    /** Tap a key. Empty when accepted; Step reports it once the key is up again. */
    FString Press(const FString& Name);
    /** Keep exactly these keys down, besides running taps. */
    void Hold(const TArray<FKey>& Keys);
    /** One controller step. */
    FEvent Step();
    void LetGo();

    /** The game may still read a key of ours, so it cannot tell who is at the controls. */
    bool IsTouching() const { return !Down.IsEmpty() || GFrameCounter <= QuietFrom; }
    /** Someone uses the real keyboard, mouse or gamepad. */
    bool SeesPerson() const;

private:
    struct FTap
    {
        FKey Key;
        FString Name;
        int32 Steps;
        uint64 Frame;
    };
    TArray<FKey> Held, Down, InMenu;
    TMap<FKey, uint64> SentAt;
    TArray<FTap> Taps;
    TWeakObjectPtr<class APlayerController> Keyboard;
    TSharedPtr<FPerson> Person;
    uint64 QuietFrom = 0;

    void Sync();
    void Recover();
    void Send(const FKey& Key, bool bDown);
};
}
