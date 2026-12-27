#pragma once

#include "CoreGlobals.h"
#include "PlayRelay.h"
#include "RelayKeys.h"

namespace PlayRelay
{
/** Turn speed and acceleration shared by every agent-driven view change. Per controller step. */
struct FEase
{
    double Speed;
    double Gain;
    int32 Rate;

    explicit FEase(int32 Rate = 60) : Speed(180. / Rate), Gain(600. / (double(Rate) * Rate)), Rate(Rate) {}

    double Next(double Current, double Error) const
    {
        const double Size = FMath::Abs(Error);
        const double Want = FMath::Sign(Error) * FMath::Min3(Speed, FMath::Sqrt(2 * Gain * Size) * .9, Size);
        return Current + FMath::Clamp(Want - Current, -Gain, Gain);
    }
};

struct FView
{
    double Yaw = 0, Pitch = 0;
    bool bValid = false;

    FView() = default;
    explicit FView(const FJsonObject& Snapshot)
    {
        // Bindings report the view with the player or beside it.
        const TSharedPtr<FJsonObject>* Self;
        const auto Read = [this](const FJsonObject& From)
        {
            return From.TryGetNumberField(TEXT("yaw"), Yaw) && From.TryGetNumberField(TEXT("pitch"), Pitch) &&
                   FMath::IsFinite(Yaw) && FMath::IsFinite(Pitch);
        };
        bValid = (Snapshot.TryGetObjectField(TEXT("self"), Self) && Read(**Self)) || Read(Snapshot);
    }
};

/**
 * Turns one view axis through the game's own mouse input. Games scale, smooth, invert or limit the
 * mouse, so measure degrees per count from a tiny nudge, follow a planned heading, then compare with
 * the view the game reports. Every finished turn corrects the measurement, and a failed one discards it.
 */
class FSteerAxis
{
    double Learned = 0; // Degrees per count, sign included. Zero until the game has answered.
    double Heading = 0, Last = 0, Speed = 0, Fraction = 0, Target = 0;
    double Anchor = 0, Planned = 0; // The last resting view, and how far the plan has turned since.
    int32 Sent = 0, Quiet = 0, Waited = 0, Fixes = 0, Way = 1;
    bool bActive = false, bFailed = false, bReversed = false;

    static constexpr int32 Nudge = 8, Rest = 4, Patience = 30, MaxFixes = 3;

    bool Settling() const
    {
        return FMath::Abs(FRotator::NormalizeAxis(Target - Heading)) < .05 && FMath::Abs(Speed) < .05;
    }

    void Measure(double View, int32 Direction)
    {
        Learned = 0;
        Last = View;
        Sent = Quiet = Waited = 0;
        Way = Direction;
    }

    void SetAnchor(double View)
    {
        Heading = Anchor = View;
        Planned = Speed = Fraction = 0;
        Quiet = Waited = 0;
    }

public:
    enum class EResult : uint8 { Turning, Faced, Blocked, Limited };

    bool IsActive() const { return bActive; }
    double Remaining() const { return bActive ? FMath::Abs(FRotator::NormalizeAxis(Target - Heading)) : 0; }
    bool NeedsView() const { return bActive && (Learned == 0 ? Sent == 0 || Sent == Nudge : Settling()); }
    void Stop() { bActive = false; }
    void Forgive() { bFailed = false; }

    // A tracked target moves on its own. Only a new wish earns new attempts.
    void Aim(double View, double NewTarget, bool bNewWish)
    {
        if (bFailed)
            return;
        if (!bActive)
        {
            SetAnchor(View);
            if (Learned == 0)
                Measure(View, NewTarget < View ? -1 : 1);
        }
        if (!bActive || bNewWish)
            Fixes = 0;
        bActive = true;
        Target = NewTarget;
    }

    EResult Step(double View, bool bValid, bool bNewFrame, const FEase& Ease, int32& Count)
    {
        Count = 0;
        const bool bLook = NeedsView();
        if (bLook)
        {
            // Several controller steps can share one engine frame, and the view changes once per frame.
            if (!bNewFrame)
                return EResult::Turning;
            if (!bValid)
                return Fail(EResult::Blocked);
            Quiet = FMath::Abs(FRotator::NormalizeAxis(View - Last)) < .01 ? Quiet + 1 : 0;
            Last = View;
        }
        if (Learned == 0)
        {
            if (bLook && Quiet < Rest && ++Waited < Patience) // Head bob never rests. Go on without.
                return EResult::Turning;
            if (Sent < Nudge)
            {
                if (Sent++ == 0)
                    Anchor = View;
                Quiet = Waited = 0;
                Count = Way;
                return EResult::Turning;
            }
            const double Moved = FRotator::NormalizeAxis(View - Anchor);
            if (FMath::Abs(Moved) < .02)
            {
                if (++Waited < Patience)
                    return EResult::Turning;
                if (bReversed)
                    return Fail(EResult::Blocked);
                // The view may rest against a limit. Try the other way once.
                bReversed = true;
                Way = -Way;
                Sent = Waited = 0;
                return EResult::Turning;
            }
            Learned = Moved / (Way * Sent);
            bReversed = false;
            SetAnchor(View);
        }
        else if (bLook)
        {
            Speed = 0;
            if (Quiet < Rest && ++Waited < Patience)
                return EResult::Turning;
            const double Left = FRotator::NormalizeAxis(Target - View);
            const double Moved = Planned + FRotator::NormalizeAxis(View - Anchor - Planned);
            const double Ratio = FMath::Abs(Planned) >= 3 ? Moved / Planned : 1;
            if (FMath::Abs(Left) <= .75)
            {
                Learned *= Ratio;
                Stop();
                return EResult::Faced;
            }
            if (Fixes++ == MaxFixes)
                return Fail(EResult::Limited);
            if (Ratio < .25 && Fixes > 1)
                return Fail(EResult::Limited);
            const int32 Away = Planned / Learned > 0 ? -1 : 1; // Off the limit, if there is one.
            SetAnchor(View);
            if (Ratio < .25 || Ratio > 4)
            {
                Measure(View, Away);
                return EResult::Turning;
            }
            Learned *= Ratio;
        }
        Speed = Ease.Next(Speed, FRotator::NormalizeAxis(Target - Heading));
        Heading = FRotator::NormalizeAxis(Heading + Speed);
        Planned += Speed;
        const double Exact = Speed / Learned + Fraction;
        Count = FMath::Clamp(FMath::RoundToInt32(Exact), -2048, 2048);
        Fraction = FMath::Clamp(Exact - Count, -1., 1.);
        return EResult::Turning;
    }

private:
    EResult Fail(EResult Result)
    {
        // A limit or a scripted camera looks like a wrong scale. Do not carry it into the next turn.
        Learned = 0;
        bReversed = false;
        bFailed = true;
        Stop();
        return Result;
    }
};

/** What a player wants from the controls right now. A new wish replaces only the parts it names. */
class FSteer
{
    FSteerAxis Yaw, Pitch;
    FString Face;
    FString Trouble;
    uint8 Move = 0;
    TArray<FKey> Hold;
    int32 Left = 0;
    int32 LookIn = 0;
    int32 Missing = 0;
    int32 Grace = 0;
    uint64 Frame = 0;
    TOptional<FVector> Mark; // Where the player last made headway.
    int32 Pushing = 0;
    double Stride = 0; // The usual way covered between two checks. Games differ in scale.
    FVector Before = FVector::ZeroVector;
    TOptional<double> Closest; // To the faced target, during this walk.
    FVector Goal = FVector::ZeroVector; // Where the target was then.
    int32 Astray = 0;                   // Checks since it last came closer.
    int32 Turning = 0;                  // Checks spent turning round before it set off.
    bool bSetOff = false;               // It came closer at least once.
    FString Quarry;                     // Whom the count is about, and which way the player walked.
    uint8 Course = 0;
    int32 Arrived = 0; // Checks since the player got there.
    bool bRemembered = false; // The faced target was a memory at the last check.
    bool bHold = false; // At a remembered place: look around on the spot instead of circling it.
    bool bSeen = false; // The faced target was in view after the last turn ended.

    static constexpr int32 Refresh = 6, Patience = 15, Settle = 10, Finish = 120; // Something may pass in front for a second.

    // In view, or remembered from this seat.
    static const FJsonObject* Find(const FJsonObject& Snapshot, const FString& Id, bool bMemory = true)
    {
        for (const TCHAR* Field : {TEXT("entities"), TEXT("recalled")})
        {
            const TArray<TSharedPtr<FJsonValue>>* Items;
            if (!bMemory && Field[0] == TEXT('r'))
                break;
            if (!Snapshot.TryGetArrayField(Field, Items))
                continue;
            for (const auto& Item : *Items)
            {
                const TSharedPtr<FJsonObject>* Entity;
                FString Name;
                if (Item && Item->TryGetObject(Entity) && (*Entity)->TryGetStringField(TEXT("id"), Name) && Name == Id)
                    return Entity->Get();
            }
        }
        return nullptr;
    }

    // Walking into something looks like walking, until the position is compared.
    bool GetsNowhere(const FJsonObject& Snapshot, int32 Rate)
    {
        const TSharedPtr<FJsonObject>* Self;
        FVector Place = FVector::ZeroVector;
        if (!Move || !Snapshot.TryGetObjectField(TEXT("self"), Self) ||
            !(*Self)->TryGetNumberField(TEXT("x"), Place.X) || !(*Self)->TryGetNumberField(TEXT("y"), Place.Y))
        {
            Mark.Reset();
            return false;
        }
        (*Self)->TryGetNumberField(TEXT("z"), Place.Z);
        if (Mark)
        {
            // A fall or a teleport is no stride. Let one outlier count for little, and not for long.
            const double Way = FVector::Distance(Before, Place);
            Stride = Stride > 0 ? FMath::Max(FMath::Min(Way, 3 * Stride), .98 * Stride) : Way;
        }
        Before = Place;
        // Headway is a small part of a second's walk. A player still turning has not set off yet.
        const double Least = FMath::Min(15., .2 * Stride * Rate / Refresh);
        if (!Mark || bHold || Yaw.Remaining() > 20 || FVector::Distance(*Mark, Place) > Least)
        {
            Mark = Place;
            Pushing = 0;
        }
        Pushing += Refresh;
        return Pushing > Rate;
    }

    // Something overhead or behind glass can be walked around forever. Three seconds without coming closer is enough.
    bool GetsNoCloser(const FJsonObject* Target, int32 Rate)
    {
        double Distance;
        if (!(Move & Up) || !Target || !Target->TryGetNumberField(TEXT("distance"), Distance))
            return false;
        if (!Closest)
        {
            bSetOff = false;
            Turning = 0;
        }
        const bool bCloser = Closest && Distance < *Closest - .1 * Stride;
        bSetOff |= bCloser;
        // Following someone who walks on is headway too. A player still turning has not set off yet,
        // but one who circles is always turning, so that excuse runs out.
        const bool bTurning = !bSetOff && Yaw.Remaining() > 20 && (Turning += Refresh) <= 3 * Rate;
        FVector Place = Goal;
        Target->TryGetNumberField(TEXT("x"), Place.X);
        Target->TryGetNumberField(TEXT("y"), Place.Y);
        Target->TryGetNumberField(TEXT("z"), Place.Z);
        const bool bWalksOn = FVector::Distance(Goal, Place) > Stride;
        if (!Closest || bHold || bWalksOn || bCloser || bTurning)
        {
            Closest = Distance;
            Goal = Place;
            Astray = 0;
        }
        Astray += Refresh;
        return Astray > 3 * Rate;
    }

    bool Reached(const FJsonObject& Snapshot) const
    {
        const FJsonObject* Entity = Move & Up && !Face.IsEmpty() ? Find(Snapshot, Face, false) : nullptr;
        bool bNear = false;
        return Entity && Entity->TryGetBoolField(TEXT("in_range"), bNear) && bNear;
    }

    // False when the target is not in view, or the player looks at its remembered place and does not see it.
    bool Track(const FJsonObject& Snapshot, const FView& View, double Slack, bool bNewWish)
    {
        const FJsonObject* Entity = Find(Snapshot, Face);
        double Bearing, Elevation = 0;
        if (!Entity || !Entity->TryGetNumberField(TEXT("bearing"), Bearing))
            return false;
        if (Yaw.IsActive() || FMath::Abs(Bearing) > Slack)
            Yaw.Aim(View.Yaw, View.Yaw + Bearing, bNewWish);
        if (Entity->TryGetNumberField(TEXT("elevation"), Elevation) &&
            (Pitch.IsActive() || FMath::Abs(Elevation) > Slack))
            Pitch.Aim(View.Pitch, FMath::Clamp(View.Pitch + Elevation, -80., 80.), bNewWish);
        // Walking keeps shifting a remembered place, so do not wait for the view to rest on it.
        return Find(Snapshot, Face, false) || (Yaw.IsActive() && FMath::Abs(Bearing) > 20) ||
               (Pitch.IsActive() && FMath::Abs(Elevation) > 20);
    }

    void Turn(const FView& View, bool bNewFrame, const FEase& Ease, FHumanInput& Input)
    {
        for (FSteerAxis* Axis : {&Yaw, &Pitch})
        {
            if (!Axis->IsActive())
                continue;
            const bool bYaw = Axis == &Yaw;
            const auto Result = Axis->Step(bYaw ? View.Yaw : View.Pitch, View.bValid, bNewFrame, Ease,
                                           bYaw ? Input.DX : Input.DY);
            if (Trouble.IsEmpty() && Result == FSteerAxis::EResult::Blocked)
                Trouble = TEXT("blocked");
            else if (Trouble.IsEmpty() && Result == FSteerAxis::EResult::Limited)
                Trouble = TEXT("limited");
        }
    }

public:
    bool IsRunning() const { return Left > 0; }
    /** Keys to keep down during this wish. */
    const TArray<FKey>& Keys() const { return Hold; }
    const FString& Problem() const { return Trouble; }

    static bool InMenu(const FJsonObject& Snapshot)
    {
        const TSharedPtr<FJsonObject>* UI;
        bool bMenu = false;
        return Snapshot.TryGetObjectField(TEXT("ui"), UI) && (*UI)->TryGetBoolField(TEXT("menu"), bMenu) && bMenu;
    }

    void Stop()
    {
        // Keep what was learned about the mouse. The game has not changed.
        Yaw.Stop();
        Pitch.Stop();
        Face.Reset();
        Trouble.Reset();
        Move = 0;
        Hold.Reset();
        Left = 0;
        Missing = 0;
        Mark.Reset();
        Arrived = 0;
        bHold = bRemembered = false;
    }

    // Something else moved the player. What comes next is another walk.
    void Forget() { Closest.Reset(); }

    // One closing event per wish. Empty when nothing was running.
    FEvent End(const TCHAR* Outcome)
    {
        if (!IsRunning())
            return {};
        FEvent Ended{TEXT("steered"), {}, Trouble.IsEmpty() ? FString(Outcome) : Trouble, {}};
        Stop();
        return Ended;
    }

    /** Empty when accepted. Changes nothing on refusal. */
    FString Request(const FJsonObject& Args, const FJsonObject& Snapshot)
    {
        static const TMap<FString, uint8> Ways = {{TEXT("none"), 0}, {TEXT("forward"), Up}, {TEXT("back"), Down},
            {TEXT("left"), EButton::Left}, {TEXT("right"), EButton::Right}, {TEXT("forward_left"), Up | EButton::Left},
            {TEXT("forward_right"), Up | EButton::Right}};
        const FView View(Snapshot);
        int32 Ticks, Angle = 0, Level = 0;
        FString Way, Name;
        const bool bTurn = Args.HasField(TEXT("turn")), bPitch = Args.HasField(TEXT("pitch"));
        const bool bFace = Args.HasField(TEXT("face")), bMove = Args.HasField(TEXT("move"));
        if (!Args.TryGetNumberField(TEXT("ticks"), Ticks) || Ticks < 1 || Ticks > 600 || (bFace && (bTurn || bPitch)) ||
            (bTurn && (!Args.TryGetNumberField(TEXT("turn"), Angle) || FMath::Abs(Angle) > 180)) ||
            (bPitch && (!Args.TryGetNumberField(TEXT("pitch"), Level) || FMath::Abs(Level) > 80)) ||
            (bFace && !Args.TryGetStringField(TEXT("face"), Name)) ||
            (bMove && (!Args.TryGetStringField(TEXT("move"), Way) || !Ways.Contains(Way))))
            return TEXT("invalid_arguments");
        TArray<FKey> Wanted;
        if (const TArray<TSharedPtr<FJsonValue>>* Names; Args.TryGetArrayField(TEXT("hold"), Names))
        {
            if (Names->Num() > FHands::MaxHeld)
                return TEXT("invalid_arguments");
            for (const auto& Value : *Names)
            {
                FKey Key;
                FString Text;
                Value->TryGetString(Text);
                if (const FString Reason = FHands::Find(Text, Key); !Reason.IsEmpty())
                    return Reason;
                Wanted.AddUnique(Key);
            }
        }
        if ((bTurn || bPitch || bFace) && !View.bValid)
            return TEXT("no_view");
        double Bearing;
        const FJsonObject* Entity = bFace ? Find(Snapshot, Name) : nullptr;
        if (bFace && (!Entity || !Entity->TryGetNumberField(TEXT("bearing"), Bearing)))
            return TEXT("not_visible");
        if (Args.HasField(TEXT("hold")))
            Hold = MoveTemp(Wanted);
        Yaw.Forgive();
        Pitch.Forgive();
        Trouble.Reset();
        Missing = 0;
        if (bFace)
        {
            Face = Name;
            Track(Snapshot, View, 0, true);
        }
        if (bTurn || bPitch)
            Face.Reset();
        if (bTurn) // A half turn has no shorter side. Keep the one that was asked for.
            Yaw.Aim(View.Yaw, View.Yaw + FMath::Clamp(double(Angle), -179.5, 179.5), true);
        if (bPitch)
            Pitch.Aim(View.Pitch, Level, true);
        if (bMove)
        {
            if (Move != Ways[Way])
                Mark.Reset();
            Move = Ways[Way];
        }
        // Several short walks to one target are one walk, unless something else moved the player in between.
        const TSharedPtr<FJsonObject>* Self;
        FVector Place = Before;
        if (Snapshot.TryGetObjectField(TEXT("self"), Self))
        {
            (*Self)->TryGetNumberField(TEXT("x"), Place.X);
            (*Self)->TryGetNumberField(TEXT("y"), Place.Y);
            (*Self)->TryGetNumberField(TEXT("z"), Place.Z);
        }
        if (Face != Quarry || Move != Course || FVector::Distance(Before, Place) > 5 * Stride)
            Closest.Reset();
        Quarry = Face;
        Course = Move;
        Left = Ticks;
        Grace = Finish;
        LookIn = 0; // Check on the next step, so nobody walks into what he already stands at.
        return {};
    }

    /** One controller step. Returns the held buttons, and an event when the wish has ended. */
    uint8 Step(const IWorld& World, const FEase& Ease, FHumanInput& Input, FEvent& Ended)
    {
        if (World.IsInputBlocked())
        {
            Trouble.Reset();
            Ended = End(TEXT("interrupted"));
            return 0;
        }
        // Observation runs the game's own sight tests, so ask only when the answer is needed.
        const bool bNewFrame = Frame != GFrameCounter;
        const bool bCheck = --LookIn <= 0 && bNewFrame;
        FView View;
        if (bNewFrame && (bCheck || Yaw.NeedsView() || Pitch.NeedsView()))
        {
            Frame = GFrameCounter;
            const auto Snapshot = World.Observe();
            View = FView(*Snapshot);
            if (InMenu(*Snapshot))
            {
                Trouble.Reset();
                Ended = End(TEXT("interrupted"));
                return 0;
            }
            const bool bReached = Reached(*Snapshot);
            bHold |= bReached;
            Arrived = !bReached ? 0 : bCheck ? Arrived + 1 : Arrived;
            // Someone who keeps pacing is never quite centred. Do not wait for that.
            if (bReached && (Left <= Refresh || Arrived > Settle || !(Yaw.IsActive() || Pitch.IsActive())))
            {
                // Walking up to something ends in front of it, facing it, not past it.
                Trouble.Reset();
                Ended = End(TEXT("reached"));
                return 0;
            }
            if (bCheck)
            {
                LookIn = Refresh;
                const bool bNowhere = GetsNowhere(*Snapshot, Ease.Rate); // Both keep count.
                if (GetsNoCloser(Face.IsEmpty() ? nullptr : Find(*Snapshot, Face), Ease.Rate) || bNowhere)
                {
                    Trouble.Reset();
                    Ended = End(TEXT("stuck"));
                    Closest.Reset(); // Said once. Another try gets its own three seconds.
                    return 0;
                }
                bHold = bReached;
                const bool bWasRemembered = bRemembered;
                bRemembered = false;
                bSeen = !Face.IsEmpty() && Find(*Snapshot, Face, false);
                if (!Face.IsEmpty() && !bSeen)
                {
                    const FJsonObject* Memory = Find(*Snapshot, Face);
                    bRemembered = Memory != nullptr;
                    if (Memory)
                        Memory->TryGetBoolField(TEXT("here"), bHold);
                    else if (bWasRemembered)
                        Missing = Patience; // The player can see that it is gone.
                    else
                        bHold = true; // Gone a moment ago. Stand and look before walking on.
                }
                // On the way to a remembered place there is nothing to miss yet. Being stuck ends that too.
                const bool bOnTheWay = bRemembered && !bHold && (Move & Up);
                if (!Face.IsEmpty() && bOnTheWay && View.bValid)
                    Track(*Snapshot, View, 3, false);
                else if (!Face.IsEmpty())
                    Missing = View.bValid && Track(*Snapshot, View, 3, false) && Missing < Patience ? 0 : Missing + 1;
                if (Missing >= Patience)
                {
                    // Stop here. Walking on would carry the player past a place he cannot see.
                    Ended = End(TEXT("lost"));
                    return 0;
                }
            }
        }
        Turn(View, bNewFrame, Ease, Input);
        const uint8 Buttons = bHold ? 0 : Move;
        const bool bTurning = Yaw.IsActive() || Pitch.IsActive();
        bSeen &= !bTurning;
        const bool bUnsure = !Face.IsEmpty() && !bSeen;
        const bool bSettled = !Move && Hold.IsEmpty() && !bTurning && !bUnsure;
        --Left;
        if (Left <= 0 && bTurning && Grace-- > 0)
        {
            // The body stops on time. The head may finish its turn, but no longer follows a target.
            if (Trouble.IsEmpty() && (Move || !Face.IsEmpty()))
                Trouble = TEXT("time");
            Face.Reset();
            Missing = 0;
            Move = 0;
            Hold.Reset();
            Left = 1;
        }
        if (Left <= 0 || bSettled)
        {
            Left = 1; // End() reports a wish that is still running.
            Ended = End(bTurning || bUnsure ? TEXT("time") : TEXT("done"));
        }
        return Buttons;
    }
};
}
