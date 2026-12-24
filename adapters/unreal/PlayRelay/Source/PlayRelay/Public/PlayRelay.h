#pragma once

#include "CoreMinimal.h"
#include "Dom/JsonObject.h"

namespace PlayRelay
{
using FObject = TSharedRef<FJsonObject>;

enum EButton : uint8
{
    Up = 1, Down = 2, Left = 4, Right = 8, Interact = 16, Menu = 32, Restart = 64
};

enum EAux : uint16
{
    Crouch = 1, Jump = 2, Sprint = 4, Primary = 8, Secondary = 16
};

struct FHumanInput
{
    int32 DX = 0;
    int32 DY = 0;
    uint16 Aux = 0;
};

struct FEvent
{
    FString Kind;
    FString Target;
    FString Reason;
    FString Route;

    static FEvent Refuse(FString Reason, FString Target = {}, FString Route = {})
    {
        return {TEXT("refused"), MoveTemp(Target), MoveTemp(Reason), MoveTemp(Route)};
    }
};

class ISimulation;

class IWorld
{
public:
    virtual ~IWorld() = default;
    virtual FObject Observe() const = 0;
    virtual FEvent Step(uint8 Buttons) = 0;
    virtual FEvent Act(const FString& Name, const FString& Target) { return FEvent::Refuse(TEXT("unsupported")); }
    // Called before Step for the remote seat only. Cancel must release held inputs.
    virtual bool SupportsFirstPerson() const { return false; }
    virtual void HumanInput(const FHumanInput& Input) {}
    virtual void Cancel() = 0;
    // True while a menu or a scene owns the controls. Ends agent steering at once.
    virtual bool IsInputBlocked() const { return false; }
    // Another driver takes the seat. Drop what the last one had seen.
    virtual void Forget() {}
    virtual FObject Inspect() const { return MakeShared<FJsonObject>(); }
    virtual ISimulation* Simulation() { return nullptr; }
};

struct FAction
{
    FString Name;
    FString Precondition;
    bool bTarget;
    FString TargetKind = {};
    TArray<FString> Choices = {};
    FString Completion = {};
};

struct FMechanic
{
    FString Id;
    int32 Version;
    TArray<FAction> Actions;
    TFunction<FEvent(IWorld&, const FString& Action, const FString& Target)> Invoke;
};

class PLAYRELAY_API FSession final
{
public:
    FSession(FString Game, IWorld& World, int32 StepsPerSecond = 60);
    ~FSession();
    FSession(const FSession&) = delete;
    FSession& operator=(const FSession&) = delete;

    bool Register(FMechanic Mechanic);
    bool Unregister(const FString& Id);
    bool Connect(const FString& Ticket, bool bGameAudio = false);
    // Game thread, only for bGameAudio sessions. Stereo pairs, native signed 16-bit.
    bool SubmitAudio(TConstArrayView<int16> Stereo, int32 Rate);
    // Native bindings can yield without replaying the game's own local input.
    void Tick(float DeltaSeconds, uint8 LocalButtons, bool bHandBack, bool bNativeInput = false);
    bool IsConnected() const;
    bool IsAgent() const;

private:
    class FImpl;
    TUniquePtr<FImpl> Impl;
};
}
