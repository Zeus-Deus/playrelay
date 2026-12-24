#pragma once

#include "PlayRelay.h"

namespace PlayRelay
{
/** Turn speed and acceleration shared by every agent-driven view change. Per controller step. */
struct FEase
{
    double Speed;
    double Gain;

    explicit FEase(int32 Rate = 60) : Speed(180. / Rate), Gain(600. / (double(Rate) * Rate)) {}

    double Next(double Current, double Error) const
    {
        const double Size = FMath::Abs(Error);
        const double Want = FMath::Sign(Error) * FMath::Min3(Speed, FMath::Sqrt(2 * Gain * Size) * .9, Size);
        return Current + FMath::Clamp(Want - Current, -Gain, Gain);
    }
};

/**
 * Turns one view axis through the game's own mouse input. Games scale, smooth, invert or limit the
 * mouse, so measure degrees per count once from a tiny nudge, follow a planned heading, then correct
 * against the view the game reports.
 */
class FSteerAxis
{
    double Learned = 0; // Degrees per count, sign included. Zero until the game has answered.
    double Heading = 0, Base = 0, Last = 0, Speed = 0, Fraction = 0, Target = 0;
    int32 Sent = 0, Quiet = 0, Waited = 0, Fixes = 0;
    bool bActive = false;

    static constexpr int32 Nudge = 8, Rest = 4, Patience = 30, MaxFixes = 3;

    bool Settling() const
    {
        return FMath::Abs(FRotator::NormalizeAxis(Target - Heading)) < .05 && FMath::Abs(Speed) < .05;
    }

public:
    enum class EResult : uint8 { Turning, Faced, Blocked, Limited };

    bool IsActive() const { return bActive; }
    bool NeedsView() const { return bActive && (Learned == 0 || Settling()); }
    void Stop() { bActive = false; }

    void Aim(double View, double NewTarget)
    {
        if (!bActive)
        {
            Heading = Base = Last = View;
            Speed = Fraction = 0;
            Sent = Quiet = Waited = 0;
        }
        bActive = true;
        Target = NewTarget;
        Fixes = 0;
    }

    // View is read only when NeedsView() was true.
    EResult Step(double View, const FEase& Ease, int32& Count)
    {
        Count = 0;
        const bool bLook = NeedsView();
        if (bLook)
        {
            Quiet = FMath::Abs(FRotator::NormalizeAxis(View - Last)) < .01 ? Quiet + 1 : 0;
            Last = View;
        }
        if (Learned == 0)
        {
            if (Sent < Nudge)
            {
                ++Sent;
                Quiet = 0;
                Count = 1;
                return EResult::Turning;
            }
            const double Moved = FRotator::NormalizeAxis(View - Base);
            const bool bMoved = FMath::Abs(Moved) >= .02;
            if (Quiet < Rest || (!bMoved && ++Waited < Patience))
                return EResult::Turning;
            if (!bMoved)
            {
                Stop();
                return EResult::Blocked;
            }
            Learned = Moved / Sent;
            Heading = View;
        }
        else if (bLook)
        {
            Speed = 0;
            if (Quiet < Rest)
                return EResult::Turning;
            if (FMath::Abs(FRotator::NormalizeAxis(Target - View)) <= .75)
            {
                Stop();
                return EResult::Faced;
            }
            if (Fixes++ == MaxFixes)
            {
                Stop();
                return EResult::Limited;
            }
            Heading = View;
        }
        Speed = Ease.Next(Speed, FRotator::NormalizeAxis(Target - Heading));
        Heading = FRotator::NormalizeAxis(Heading + Speed);
        const double Exact = Speed / Learned + Fraction;
        Count = FMath::Clamp(FMath::RoundToInt32(Exact), -2048, 2048);
        Fraction = FMath::Clamp(Exact - Count, -1., 1.);
        return EResult::Turning;
    }
};

struct FView
{
    double Yaw = 0, Pitch = 0;
    bool bValid = false;

    explicit FView(const FJsonObject& Snapshot)
    {
        const TSharedPtr<FJsonObject>* Self;
        bValid = Snapshot.TryGetObjectField(TEXT("self"), Self) && (*Self)->TryGetNumberField(TEXT("yaw"), Yaw) &&
                 (*Self)->TryGetNumberField(TEXT("pitch"), Pitch) && FMath::IsFinite(Yaw) && FMath::IsFinite(Pitch);
    }
};

/** What a player wants from the controls right now. A new wish replaces only the parts it names. */
class FSteer
{
    FSteerAxis Yaw, Pitch;
    FString Face;
    uint8 Move = 0;
    int32 Left = 0;
    int32 RefreshIn = 0;

    static const FJsonObject* Find(const FJsonObject& Snapshot, const FString& Id)
    {
        const TArray<TSharedPtr<FJsonValue>>* Items;
        if (Snapshot.TryGetArrayField(TEXT("entities"), Items))
            for (const auto& Item : *Items)
            {
                const TSharedPtr<FJsonObject>* Entity;
                FString Name;
                if (Item && Item->TryGetObject(Entity) && (*Entity)->TryGetStringField(TEXT("id"), Name) && Name == Id)
                    return Entity->Get();
            }
        return nullptr;
    }

    // False when the target is not in view or the game reports no direction to it.
    bool Track(const FJsonObject& Snapshot, const FView& View, double Slack)
    {
        const FJsonObject* Entity = Find(Snapshot, Face);
        double Bearing, Elevation;
        if (!Entity || !Entity->TryGetNumberField(TEXT("bearing"), Bearing))
            return false;
        if (Yaw.IsActive() || FMath::Abs(Bearing) > Slack)
            Yaw.Aim(View.Yaw, View.Yaw + Bearing);
        if (Entity->TryGetNumberField(TEXT("elevation"), Elevation) &&
            (Pitch.IsActive() || FMath::Abs(Elevation) > Slack))
            Pitch.Aim(View.Pitch, FMath::Clamp(View.Pitch + Elevation, -80., 80.));
        return true;
    }

public:
    bool IsRunning() const { return Left > 0; }

    void Stop()
    {
        // Keep what was learned about the mouse. The game has not changed.
        Yaw.Stop();
        Pitch.Stop();
        Face.Reset();
        Move = 0;
        Left = 0;
    }

    /** Empty when accepted. Changes nothing on refusal. */
    FString Request(const FJsonObject& Args, const FJsonObject& Snapshot)
    {
        static const TMap<FString, uint8> Ways = {{TEXT("none"), 0}, {TEXT("forward"), Up}, {TEXT("back"), Down},
            {TEXT("left"), EButton::Left}, {TEXT("right"), EButton::Right}, {TEXT("forward_left"), Up | EButton::Left},
            {TEXT("forward_right"), Up | EButton::Right}};
        const FView View(Snapshot);
        int32 Ticks, Turn = 0, Level = 0;
        FString Way, Name;
        const bool bTurn = Args.HasField(TEXT("turn")), bPitch = Args.HasField(TEXT("pitch"));
        const bool bFace = Args.HasField(TEXT("face")), bMove = Args.HasField(TEXT("move"));
        if (!Args.TryGetNumberField(TEXT("ticks"), Ticks) || Ticks < 1 || Ticks > 600 || (bFace && (bTurn || bPitch)) ||
            (bTurn && (!Args.TryGetNumberField(TEXT("turn"), Turn) || FMath::Abs(Turn) > 180)) ||
            (bPitch && (!Args.TryGetNumberField(TEXT("pitch"), Level) || FMath::Abs(Level) > 80)) ||
            (bFace && !Args.TryGetStringField(TEXT("face"), Name)) ||
            (bMove && (!Args.TryGetStringField(TEXT("move"), Way) || !Ways.Contains(Way))))
            return TEXT("invalid_arguments");
        if ((bTurn || bPitch || bFace) && !View.bValid)
            return TEXT("no_view");
        if (bFace)
        {
            const FString Before = MoveTemp(Face);
            Face = Name;
            if (!Track(Snapshot, View, 0))
            {
                Face = Before;
                return TEXT("not_visible");
            }
            RefreshIn = 6;
        }
        if (bTurn || bPitch)
            Face.Reset();
        if (bTurn)
            Yaw.Aim(View.Yaw, View.Yaw + Turn);
        if (bPitch)
            Pitch.Aim(View.Pitch, Level);
        if (bMove)
            Move = Ways[Way];
        Left = Ticks;
        return {};
    }

    /** One controller step. Returns the held buttons, and an event when the wish has ended. */
    uint8 Step(const IWorld& World, const FEase& Ease, FHumanInput& Input, FEvent& Ended)
    {
        const bool bTrack = !Face.IsEmpty() && --RefreshIn <= 0;
        if (bTrack || Yaw.NeedsView() || Pitch.NeedsView())
        {
            // Observation runs the game's own sight tests, so ask only when the answer is needed.
            const auto Snapshot = World.Observe();
            const FView View(*Snapshot);
            if (bTrack && View.bValid)
            {
                Track(*Snapshot, View, 3);
                RefreshIn = 6;
            }
            Turn(View, Ease, Input, Ended);
        }
        else
            Turn(FView(*MakeShared<FJsonObject>()), Ease, Input, Ended);
        const uint8 Buttons = Move;
        const bool bDone = !Move && Face.IsEmpty() && !Yaw.IsActive() && !Pitch.IsActive();
        const bool bFaced = !Move && !Face.IsEmpty() && !Yaw.IsActive() && !Pitch.IsActive();
        if (--Left <= 0 || bDone || bFaced)
        {
            const bool bLate = Yaw.IsActive() || Pitch.IsActive();
            if (Ended.Kind.IsEmpty())
                Ended = {TEXT("steered"), bLate ? TEXT("time") : TEXT("done"), {}, TEXT("steer")};
            Stop();
        }
        return Buttons;
    }

private:
    void Turn(const FView& View, const FEase& Ease, FHumanInput& Input, FEvent& Ended)
    {
        for (FSteerAxis* Axis : {&Yaw, &Pitch})
        {
            if (!Axis->IsActive())
                continue;
            const auto Result = Axis->Step(Axis == &Yaw ? View.Yaw : View.Pitch, Ease, Axis == &Yaw ? Input.DX : Input.DY);
            if (Result == FSteerAxis::EResult::Blocked)
                Ended = FEvent::Refuse(TEXT("view_blocked"), {}, TEXT("steer"));
            else if (Result == FSteerAxis::EResult::Limited)
                Ended = FEvent::Refuse(TEXT("view_limited"), {}, TEXT("steer"));
        }
    }
};
}
