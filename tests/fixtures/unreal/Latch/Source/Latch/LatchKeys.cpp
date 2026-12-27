#include "LatchMode.h"

#include "Engine/Engine.h"
#include "Engine/GameViewportClient.h"
#include "Engine/World.h"
#include "Framework/Application/SlateApplication.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "GameFramework/PlayerController.h"
#include "InputCoreTypes.h"
#include "InputKeyEventArgs.h"
#include "Misc/CommandLine.h"
#include "Widgets/SCompoundWidget.h"

#if LATCH_WITH_RELAY && __has_include("PlayRelayPawn.h")
#include "PlayRelayPawn.h"
#endif

namespace
{
/** A menu that takes the keys away from the player controller, like most game menus. */
class SLatchMenu final : public SCompoundWidget
{
public:
    SLATE_BEGIN_ARGS(SLatchMenu) {}
    SLATE_END_ARGS()
    void Construct(const FArguments&) {}
    virtual bool SupportsKeyboardFocus() const override { return true; }
    virtual FReply OnKeyDown(const FGeometry&, const FKeyEvent& Event) override
    {
        UE_LOG(LogTemp, Display, TEXT("Latch: menu got %s"), *Event.GetKey().ToString());
        if (Event.GetKey() == EKeys::Enter)
        {
            GEngine->GameViewport->RemoveViewportWidgetContent(AsShared());
            FSlateApplication::Get().SetAllUserFocusToGameViewport();
        }
        return FReply::Handled();
    }
};
}

/** What the key checks need: a menu, a second pair of hands, and a move that only works from the ground. */
void ALatchMode::StartKeys()
{
#if defined(PLAYRELAY_PAWN_EXTENSIONS)
    if (FParse::Param(FCommandLine::Get(), TEXT("LatchVault")))
        VaultHook = PlayRelay::OnPawnBinding().AddLambda([](APawn&, PlayRelay::FPawnWorld& World, PlayRelay::FSession& Session)
        {
            Session.Register({TEXT("latch.vault"), 1, {{TEXT("vault"), TEXT("Leap forward from the ground"), false, TEXT("none")}},
                [Pawns = &World](PlayRelay::IWorld&, const FString&, const FString&)
                {
                    auto* PC = GEngine->GetFirstLocalPlayerController(GEngine->GameViewport->GetWorld());
                    auto* Walker = PC ? Cast<ALatchWalker>(PC->GetPawn()) : nullptr;
                    if (!Walker || !Pawns->CanAct() || !Walker->GetCharacterMovement()->IsMovingOnGround())
                        return PlayRelay::FEvent::Refuse(TEXT("airborne"));
                    Walker->LaunchCharacter(FVector(250, 0, 320), true, true);
                    // A launch takes effect on the next movement update. Until then nobody may leap again.
                    Walker->GetCharacterMovement()->SetMovementMode(MOVE_Falling);
                    return PlayRelay::FEvent{TEXT("vaulted"), {}, {}, TEXT("vault")};
                }});
        });
#endif
}

void ALatchMode::StopKeys()
{
#if defined(PLAYRELAY_PAWN_EXTENSIONS)
    PlayRelay::OnPawnBinding().Remove(VaultHook);
#endif
}

void ALatchMode::TickKeys(APlayerController& PC)
{
    if (PC.WasInputKeyJustPressed(EKeys::F1))
        UE_LOG(LogTemp, Display, TEXT("Latch: F1 with view mode %d"), GEngine->GameViewport->ViewModeIndex);
    if (PC.WasInputKeyJustPressed(EKeys::K))
        PC.FlushPressedKeys(); // What the engine does when its window loses the focus.
    if (PC.WasInputKeyJustPressed(EKeys::M))
    {
        auto Menu = SNew(SLatchMenu);
        GEngine->GameViewport->AddViewportWidgetContent(Menu);
        FSlateApplication::Get().SetAllUserFocus(Menu);
        UE_LOG(LogTemp, Display, TEXT("Latch: menu open"));
    }
    // The way a real keyboard reaches the game, a second after the agent went to sprint.
    if (!FParse::Param(FCommandLine::Get(), TEXT("LatchPerson")))
        return;
    const double Now = GetWorld()->GetTimeSeconds();
    if (PersonAt < 0 && PC.IsInputKeyDown(EKeys::LeftShift))
        PersonAt = Now + 1;
    if (PersonAt > 0 && Now > PersonAt)
    {
        PersonAt = 0;
        auto& Slate = FSlateApplication::Get();
        Slate.SetAllUserFocusToGameViewport();
        Slate.ProcessKeyDownEvent(FKeyEvent(EKeys::W, FModifierKeysState(), 0, false, 0, 0));
        if (!PC.IsInputKeyDown(EKeys::W)) // Without a picture the viewport has no size and passes nothing on.
            PC.InputKey(FInputKeyEventArgs::CreateSimulated(EKeys::W, IE_Pressed, 1));
        UE_LOG(LogTemp, Display, TEXT("Latch: a person pressed W"));
        PersonSeen = Now + .5;
    }
    if (PersonSeen > 0 && Now > PersonSeen)
    {
        PersonSeen = 0;
        const auto* Walker = Cast<ALatchWalker>(PC.GetPawn());
        UE_LOG(LogTemp, Display, TEXT("Latch: after the person, W %d, Shift %d, top speed %.0f, frame %.3f"),
            PC.IsInputKeyDown(EKeys::W), PC.IsInputKeyDown(EKeys::LeftShift),
            Walker ? Walker->GetCharacterMovement()->MaxWalkSpeed : 0, GetWorld()->GetDeltaSeconds());
    }
}
