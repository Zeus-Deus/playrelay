#include "GardenHUD.h"

#include "Engine/Canvas.h"
#include "Engine/Engine.h"
#include "Engine/World.h"
#include "GardenBoard.h"
#include "GardenMode.h"
#include "GardenState.h"

void AGardenHUD::DrawHUD()
{
    Super::DrawHUD();
    const AGardenMode* Mode = GetWorld()->GetAuthGameMode<AGardenMode>();
    if (!Canvas || !Mode || !Mode->State())
        return;
    const auto& Data = *Mode->State();
    const float Scale = FMath::Min(Canvas->SizeX / 1600.f, Canvas->SizeY / 900.f);
    const float Left = (Canvas->SizeX - 1600 * Scale) / 2;
    const float Top = (Canvas->SizeY - 900 * Scale) / 2;
    const FLinearColor Ink(0.008f, 0.035f, 0.054f, 0.96f), Mint(0.32f, 1, 0.77f),
                       Paper(1, 0.96f, 0.8f), Gold(1, 0.62f, 0.15f);
    auto Box = [&](float X, float Y, float W, float H, FLinearColor Color)
    {
        DrawRect(Color, Left + X * Scale, Top + Y * Scale, W * Scale, H * Scale);
    };
    auto Label = [&](const FString& Text, float X, float Y, float Height, FLinearColor Color, float Align = 0.f)
    {
        UFont* Font = GEngine->GetLargeFont();
        float W = 0, H = 0;
        GetTextSize(Text, W, H, Font, 1);
        const float Size = Height * Scale / FMath::Max(H, 1.f);
        DrawText(Text, Color, Left + X * Scale - Align * W * Size, Top + Y * Scale, Font, Size);
    };
    const FGardenState& State = Mode->GameStateView();
    Box(0, 0, 1600, 80, Ink);
    Box(34, 25, 8, 30, Mint);
    Label(TEXT("SIGNAL GARDEN"), 58, 24, 31, Paper);
    Label(FString::Printf(TEXT("GARDEN   %02d / 03"), Data.round), 380, 28, 24, Mint);
    Label(State.Objective(), 880, 25, 29, Paper, 0.5f);
    Label(FString::Printf(TEXT("%04d   PTS"), Data.score), 1550, 23, 33, Gold, 1);

    for (int32 I = 0; I < Garden::TargetCount; ++I)
    {
        const auto Point = Data.targets[I];
        const FVector Screen = Project(AGardenBoard::Space(Point.x, Point.y, 0));
        const float X = (Screen.X - Left) / Scale;
        const float Y = (Screen.Y - Top) / Scale + (I == Garden::Gate ? 76 : 62);
        const float Width = I == Garden::Gate ? 178 : 130;
        const bool bActive = I == Garden::Gate ? Data.open : (Data.powered & (1 << I)) != 0;
        Box(X - Width / 2, Y, Width, 32, Ink);
        if (Data.goal == I || bActive)
            Box(X - Width / 2, Y + 32, Width, 4, bActive ? Mint : Gold);
        Label(UTF8_TO_TCHAR(Garden::label(I)), X, Y + 4, 23, bActive ? Mint : Paper, 0.5f);
    }
    Box(0, 844, 1600, 56, Ink);
    Label(Mode->AgentDriving() ? TEXT("AGENT DRIVING") : TEXT("YOU ARE DRIVING"), 38, 860, 23, Mint);
    const FString Prompt = State.Prompt();
    if (!Prompt.IsEmpty())
        Label(Prompt, 800, 856, 29, Gold, 0.5f);
    Label(Mode->Connected() ? TEXT("WASD    E Use    M Map    Tab Agent") : TEXT("WASD    E Use    M Map    R Restart"),
          1560, 860, 22, Paper, 1);
    if (!Data.menu)
        return;
    Box(0, 0, 1600, 900, FLinearColor(0, 0.014f, 0.03f, 0.76f));
    Box(470, 160, 660, 580, Ink);
    Box(470, 160, 660, 6, Mint);
    Label(TEXT("Route map"), 522, 206, 52, Paper);
    Label(TEXT("Activate each beacon, then open the gate."), 522, 274, 23, Mint);
    for (int32 I = 0; I < Garden::TargetCount; ++I)
    {
        const float Y = 330.f + I * 70;
        const bool bActive = I == Garden::Gate ? Data.open : (Data.powered & (1 << I)) != 0;
        Box(520, Y, 560, 60, FLinearColor(0.02f, 0.08f, 0.1f));
        Label(UTF8_TO_TCHAR(Garden::label(I)), 540, Y + 16, 26, Paper);
        const auto P = Data.targets[I];
        FString Hint = P.x > 800 ? TEXT("East") : TEXT("West");
        if (P.y != 480)
            Hint = (P.y > 480 ? FString(TEXT("South ")) : FString(TEXT("North "))) + Hint;
        Label(bActive ? TEXT("Online") : Hint, 1058, Y + 18, 24, bActive ? Mint : Gold, 1);
    }
    Label(TEXT("M    Close map"), 800, 657, 27, Gold, 0.5f);
}
