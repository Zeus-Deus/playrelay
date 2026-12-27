#include "RelayKeys.h"

#include "Components/InputComponent.h"
#include "Dom/JsonValue.h"
#include "Engine/Engine.h"
#include "Engine/GameViewportClient.h"
#include "Engine/World.h"
#include "Framework/Application/IInputProcessor.h"
#include "Framework/Application/SlateApplication.h"
#include "GameFramework/Character.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "GameFramework/InputSettings.h"
#include "GameFramework/PlayerController.h"
#include "GameFramework/PlayerInput.h"
#include "GenericPlatform/GenericPlatformInputDeviceMapper.h"
#include "InputKeyEventArgs.h"
#include "Misc/ScopeExit.h"
#include "RelayMechanics.h"
#include "UObject/UObjectIterator.h"
#include "UObject/UnrealType.h"
#include "Widgets/SViewport.h"

namespace PlayRelay
{
/** Hears the real devices before the game does. Our own keys do not come from there. */
class FPerson final : public IInputProcessor
{
    uint64 Last = 0;
    TSet<FKey> Real;

    bool Heard()
    {
        if (!bOurs)
            Last = GFrameCounter;
        return false; // Only listens.
    }

public:
    bool bOurs = false;

    bool IsActive() const { return Last && GFrameCounter - Last <= 2; }
    bool Holds(const FKey& Key) const { return Real.Contains(Key); }

    virtual void Tick(const float, FSlateApplication&, TSharedRef<ICursor>) override {}
    virtual bool HandleKeyDownEvent(FSlateApplication&, const FKeyEvent& Event) override
    {
        // F8 hands back to the agent. Alt and Command are for switching windows.
        const FKey Key = Event.GetKey();
        if (!bOurs)
            Real.Add(Key);
        const bool bDesktop = Key == EKeys::F8 || Key == EKeys::LeftAlt || Key == EKeys::RightAlt ||
                              Key == EKeys::LeftCommand || Key == EKeys::RightCommand;
        return bDesktop ? false : Heard();
    }
    virtual bool HandleKeyUpEvent(FSlateApplication&, const FKeyEvent& Event) override
    {
        if (!bOurs)
            Real.Remove(Event.GetKey());
        return false;
    }
    virtual bool HandleAnalogInputEvent(FSlateApplication&, const FAnalogInputEvent& Event) override
    {
        return FMath::Abs(Event.GetAnalogValue()) > .2f ? Heard() : false;
    }
    virtual bool HandleMouseMoveEvent(FSlateApplication& Slate, const FPointerEvent& Event) override
    {
        // A cursor that crosses the window plays nothing. It must be the game's.
        const auto View = Slate.GetGameViewport();
        return View && View->HasMouseCapture() && !Event.GetCursorDelta().IsNearlyZero() ? Heard() : false;
    }
    virtual bool HandleMouseButtonDownEvent(FSlateApplication&, const FPointerEvent& Event) override
    {
        Real.Add(Event.GetEffectingButton());
        return Heard();
    }
    virtual bool HandleMouseButtonUpEvent(FSlateApplication&, const FPointerEvent& Event) override
    {
        Real.Remove(Event.GetEffectingButton());
        return false;
    }
    virtual bool HandleMouseWheelOrGestureEvent(FSlateApplication&, const FPointerEvent&, const FPointerEvent*) override
    {
        return Heard();
    }
    virtual const TCHAR* GetDebugName() const override { return TEXT("PlayRelay"); }
};

static APlayerController* LocalPlayer()
{
    if (!GEngine || IsEngineExitRequested())
        return nullptr;
    for (const FWorldContext& Context : GEngine->GetWorldContexts())
        if (Context.WorldType == EWorldType::Game && Context.World())
            if (auto* PC = GEngine->GetFirstLocalPlayerController(Context.World()); IsValid(PC) && PC->PlayerInput)
                return PC;
    return nullptr;
}

FEvent FFeet::Step()
{
    const auto* PC = LocalPlayer();
    const auto* Player = PC ? Cast<ACharacter>(PC->GetPawn()) : nullptr;
    const auto* Legs = Player ? Player->GetCharacterMovement() : nullptr;
    if (Legs && Legs->IsFalling())
        ++Airborne;
    else
    {
        // A step down the stairs is no jump.
        const bool bLanded = Airborne > 6 && Legs && Legs->IsMovingOnGround();
        Airborne = 0;
        if (bLanded)
            return {TEXT("landed"), {}, {}, TEXT("feet")};
    }
    return {};
}

/** The engine's own gameplay debugger listens next to the game and shows what no player may see. */
static bool IsDebugger(const UInputComponent& Input)
{
    return Input.GetFName() == TEXT("GameplayDebug_Input");
}

static bool OpensDebugger(const FKey& Key)
{
    const APlayerController* PC = LocalPlayer();
    for (TObjectIterator<UInputComponent> It; PC && It; ++It)
        if (IsDebugger(**It) && PC->IsInputComponentInStack(*It) &&
            It->KeyBindings.ContainsByPredicate([&](const FInputKeyBinding& Binding) { return Binding.Chord.Key == Key; }))
            return true;
    return false;
}

/** A menu made of widgets gets its keys from the focus, not from the player controller. */
static bool MenuHasFocus()
{
    auto& Slate = FSlateApplication::Get();
    const auto Focus = Slate.GetUserFocusedWidget(Slate.GetUserIndexForKeyboard());
    const auto View = Slate.GetGameViewport();
    if (!Focus || !View || Focus == View)
        return false;
    for (auto Parent = Focus->GetParentWidget(); Parent; Parent = Parent->GetParentWidget())
        if (Parent == View)
            return true;
    return false;
}

/** The game takes no input now, unless a widget does. */
static bool IsDeaf()
{
    return GEngine && GEngine->GameViewport && GEngine->GameViewport->IgnoreInput();
}

FHands::~FHands()
{
    LetGo();
    if (Person && FSlateApplication::IsInitialized())
        FSlateApplication::Get().UnregisterInputPreProcessor(Person);
}

bool FHands::IsAvailable() { return FSlateApplication::IsInitialized() && LocalPlayer(); }

bool FHands::SeesPerson() const { return Person && Person->IsActive(); }

FString FHands::Find(const FString& Name, FKey& Key)
{
    if (!IsRelayId(Name))
        return TEXT("unknown_key");
    Key = FKey(*Name);
    if (!Key.IsValid() || Key == EKeys::AnyKey || Key.IsAnalog() || Key.IsTouch() || Key.IsGesture())
        return TEXT("unknown_key");
    // The console is no player's tool. F7 and F8 pass the seat between people and agents.
    const bool bReserved = Key == EKeys::F7 || Key == EKeys::F8 || Key == EKeys::LeftCommand ||
                           Key == EKeys::RightCommand || GetDefault<UInputSettings>()->ConsoleKeys.Contains(Key) || OpensDebugger(Key);
    return bReserved ? TEXT("reserved_key") : TEXT("");
}

FString FHands::Press(const FString& Name)
{
    FKey Key;
    if (const FString Reason = Find(Name, Key); !Reason.IsEmpty())
        return Reason;
    if (!LocalPlayer())
        return TEXT("no_player");
    if (Down.Contains(Key))
        return TEXT("already_held");
    if (IsDeaf() && (Key.IsMouseButton() || !MenuHasFocus()))
        return TEXT("input_blocked");
    Taps.Add({Key, Name, 0, GFrameCounter});
    Sync();
    return {};
}

void FHands::Hold(const TArray<FKey>& Keys)
{
    if (Held == Keys)
        return;
    Held = Keys;
    Sync();
}

FEvent FHands::Step()
{
    if (Down.IsEmpty() && Held.IsEmpty() && Taps.IsEmpty())
        return {};
    Recover();
    FEvent Done;
    // Long enough for a game that looks once per frame, and for one that looks at a fixed rate.
    for (int32 Index = 0; Index < Taps.Num(); ++Index)
    {
        FTap& Tap = Taps[Index];
        if (++Tap.Steps < 4 || GFrameCounter < Tap.Frame + 2 || !Done.Kind.IsEmpty())
            continue;
        Done = {TEXT("pressed"), Tap.Name, {}, TEXT("keys")};
        Taps.RemoveAt(Index--);
    }
    Sync();
    return Done;
}

/** The engine drops every key when its window loses the focus. The agent still holds his. */
void FHands::Recover()
{
    const auto* PC = Keyboard.Get();
    if (!PC || !PC->PlayerInput)
        return;
    for (const FKey& Key : Held)
        if (Down.Contains(Key) && !InMenu.Contains(Key) && GFrameCounter > SentAt.FindRef(Key) + 10 &&
            !PC->PlayerInput->IsPressed(Key))
            Down.Remove(Key); // Sync presses it again.
}

void FHands::LetGo()
{
    Held.Reset();
    Taps.Reset();
    Sync();
}

void FHands::Sync()
{
    APlayerController* PC = LocalPlayer();
    if (PC != Keyboard.Get())
    {
        // Another level or player starts with every key up.
        Down.Reset();
        InMenu.Reset();
        Keyboard = PC;
    }
    if (!PC)
        return;
    const auto Wanted = [this](const FKey& Key)
    { return Held.Contains(Key) || Taps.ContainsByPredicate([&](const FTap& Tap) { return Tap.Key == Key; }); };
    for (const FKey& Key : TArray<FKey>(Down))
        if (!Wanted(Key))
            Send(Key, false);
    TArray<FKey> Next = Held;
    for (const FTap& Tap : Taps)
        Next.AddUnique(Tap.Key);
    for (const FKey& Key : Next)
        if (!Down.Contains(Key))
            Send(Key, true);
}

void FHands::Send(const FKey& Key, bool bDown)
{
    auto* PC = Keyboard.Get();
    if (!PC || !PC->PlayerInput || !FSlateApplication::IsInitialized())
        return;
    const bool bMenu = bDown ? !Key.IsMouseButton() && MenuHasFocus() : InMenu.Contains(Key);
    if (bDown && !bMenu && IsDeaf())
        return; // Tried again on the next step.
    auto& Slate = FSlateApplication::Get();
    if (!Person)
    {
        Person = MakeShared<FPerson>();
        Slate.RegisterInputPreProcessor(Person);
    }
    if (bDown)
        Down.Add(Key);
    else
        Down.Remove(Key);
    SentAt.Add(Key, GFrameCounter);
    QuietFrom = GFrameCounter + 3;
    if (!bDown && Person->IsActive() && Person->Holds(Key))
    {
        InMenu.Remove(Key);
        return; // A person took over with a finger on the same key.
    }

    // Development builds bind keys such as F1 to engine commands. Those are not part of the game.
    TStrongObjectPtr<UPlayerInput> Input(PC->PlayerInput);
    TArray<FKeyBind> Commands;
    Swap(Commands, Input->DebugExecBindings);
    Person->bOurs = true;
    ON_SCOPE_EXIT
    {
        Swap(Commands, Input->DebugExecBindings);
        Person->bOurs = false;
    };
    if (bMenu) // A key goes up where it went down, also when it closed the menu.
    {
        const uint32 *Code = nullptr, *Char = nullptr;
        FInputKeyManager::Get().GetCodesFromKey(Key, Code, Char);
        const FKeyEvent Event(Key, FModifierKeysState(), Slate.GetUserIndexForKeyboard(), false, Char ? *Char : 0,
                              Code ? *Code : 0);
        if (bDown)
        {
            InMenu.Add(Key);
            Slate.ProcessKeyDownEvent(Event);
        }
        else
        {
            InMenu.Remove(Key);
            Slate.ProcessKeyUpEvent(Event);
        }
        return;
    }
    const auto Device = IPlatformInputDeviceMapper::Get().GetPrimaryInputDeviceForUser(PC->GetPlatformUserId());
    PC->InputKey(FInputKeyEventArgs::CreateSimulated(Key, bDown ? IE_Pressed : IE_Released, bDown ? 1.f : 0.f, -1, Device));
}

void FHands::Describe(FJsonObject& Info)
{
    const APlayerController* PC = LocalPlayer();
    if (!PC)
        return;
    TMap<FKey, TArray<FString>> Known;
    const auto Add = [&Known](const FKey& Key, const FString& Does)
    {
        FKey Usable;
        if (!Find(Key.ToString(), Usable).IsEmpty())
            return;
        auto& Names = Known.FindOrAdd(Key);
        if (!Does.IsEmpty() && Names.Num() < 4)
            Names.AddUnique(Does.Left(64));
    };
    for (const auto& Map : PC->PlayerInput->ActionMappings)
        Add(Map.Key, Map.ActionName.ToString());
    for (const auto& Map : PC->PlayerInput->AxisMappings)
        Add(Map.Key, Map.AxisName.ToString() + (Map.Scale < 0 ? TEXT("-") : TEXT("+")));
    // Enhanced Input is a plugin that a project may leave out, so read its live mappings by name.
    if (const auto* List = FindFProperty<FArrayProperty>(PC->PlayerInput->GetClass(), TEXT("EnhancedActionMappings")))
        if (const auto* Row = CastField<FStructProperty>(List->Inner))
        {
            const auto* Action = FindFProperty<FObjectPropertyBase>(Row->Struct, TEXT("Action"));
            const auto* Key = FindFProperty<FStructProperty>(Row->Struct, TEXT("Key"));
            FScriptArrayHelper_InContainer Rows(List, PC->PlayerInput.Get());
            for (int32 Index = 0; Action && Key && Key->Struct == FKey::StaticStruct() && Index < Rows.Num(); ++Index)
            {
                const UObject* Does = Action->GetObjectPropertyValue_InContainer(Rows.GetRawPtr(Index));
                Add(*Key->ContainerPtrToValuePtr<FKey>(Rows.GetRawPtr(Index)), Does ? Does->GetName() : FString());
            }
        }
    for (TObjectIterator<UInputComponent> It; It; ++It)
        if (!IsDebugger(**It) && PC->IsInputComponentInStack(*It))
            for (const auto& Binding : It->KeyBindings)
                Add(Binding.Chord.Key, {});

    bool bKeyboard = false;
    for (const auto& Entry : Known)
        bKeyboard |= !Entry.Key.IsGamepadKey();
    TArray<TSharedPtr<FJsonValue>> Controls;
    for (const auto& Entry : Known)
    {
        // The same action on a gamepad adds nothing.
        if ((bKeyboard && Entry.Key.IsGamepadKey()) || Controls.Num() == 64)
            continue;
        auto Item = MakeShared<FJsonObject>();
        Item->SetStringField(TEXT("key"), Entry.Key.ToString());
        TArray<TSharedPtr<FJsonValue>> Names;
        for (const FString& Name : Entry.Value)
            Names.Add(MakeShared<FJsonValueString>(Name));
        if (!Names.IsEmpty())
            Item->SetArrayField(TEXT("does"), MoveTemp(Names));
        Controls.Add(MakeShared<FJsonValueObject>(Item));
    }
    Info.SetArrayField(TEXT("controls"), MoveTemp(Controls));
}
}
