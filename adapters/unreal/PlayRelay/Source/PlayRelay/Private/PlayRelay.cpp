#include "PlayRelay.h"

#include "Dom/JsonValue.h"
#include "HAL/PlatformTime.h"
#include "Misc/App.h"
#include "Misc/CommandLine.h"
#include "ProfilingDebugging/CpuProfilerTrace.h"
#include "RelayAudio.h"
#include "RelayChannel.h"
#include "RelayEvents.h"
#include "RelayLab.h"
#include "RelayMechanics.h"
#include "RelayProfile.h"
#include "RelaySteer.h"
#include "RelayVideo.h"

namespace PlayRelay
{
enum class EDriver { Agent, Remote, Local };

static FObject Success(FObject Payload)
{
    auto Out = MakeShared<FJsonObject>();
    Out->SetObjectField(TEXT("result"), Payload);
    return Out;
}

static FObject Error(const FString& Code, FObject Details = MakeShared<FJsonObject>())
{
    auto Out = MakeShared<FJsonObject>();
    auto Failure = MakeShared<FJsonObject>();
    Failure->SetStringField(TEXT("code"), Code);
    Failure->SetObjectField(TEXT("details"), Details);
    Out->SetObjectField(TEXT("error"), Failure);
    return Out;
}

static bool ReadButtons(const FJsonObject& Args, uint8& Mask)
{
    static const TArray<FString> Names = {TEXT("up"), TEXT("down"), TEXT("left"), TEXT("right"),
                                          TEXT("interact"), TEXT("menu"), TEXT("restart")};
    const TArray<TSharedPtr<FJsonValue>>* Buttons;
    if (!Args.TryGetArrayField(TEXT("keys"), Buttons))
        return false;
    Mask = 0;
    for (const auto& Value : *Buttons)
    {
        FString Button;
        int32 Index;
        if (!Value->TryGetString(Button) || !Names.Find(Button, Index) || (Mask & (1 << Index)))
            return false;
        Mask |= 1 << Index;
    }
    return true;
}

static bool OptionalInt(const FJsonObject& Args, const TCHAR* Field, int32 Low, int32 High, int32& Out)
{
    Out = 0;
    if (!Args.HasField(Field))
        return true;
    double Number;
    if (!Args.HasTypedField<EJson::Number>(Field) || !Args.TryGetNumberField(Field, Number) ||
        !FMath::IsFinite(Number) || Number < Low || Number > High || Number != FMath::TruncToDouble(Number))
        return false;
    Out = static_cast<int32>(Number);
    return true;
}

class FSession::FImpl
{
public:
    FImpl(FString Name, IWorld& InWorld, int32 Steps)
        : Game(MoveTemp(Name)), World(InWorld), Rate(FMath::Clamp(Steps, 1, 240)) {}

    FString Game;
    IWorld& World;
    int32 Rate;
    FMechanics Mechanics;
    FEvents Events;
    FProfile Profile;
    FChannel Channel;
    TUniquePtr<FVideo> Video;
    TUniquePtr<FAudio> Audio;
    bool bEnableAudio = false;
    bool bSuppliedAudio = false;
    TUniquePtr<FLab> Lab;
    int32 Speed = 1;
    int64 Tick = 0;
    int64 Sent = 0;
    double Accumulator = 0;
    EDriver Driver = EDriver::Local;
    FString Lease;
    uint8 Held = 0;
    uint8 Pending = 0;
    FHumanInput Human;
    FSteer Steer;
    FHands Hands;
    FFeet Feet;
    uint16 PendingAux = 0;
    double Expires = 0;
    bool bWaitForRelease = false;

    FString DriverName() const { return Driver == EDriver::Agent ? TEXT("agent") : TEXT("human"); }

    void ClearInput()
    {
        Held = Pending = 0;
        PendingAux = 0;
        Human = {};
        Steer.Stop();
        Steer.Forget();
        Hands.LetGo();
    }

    void Handoff(EDriver Next)
    {
        World.Cancel();
        World.Forget();
        if (Lab)
            Lab->OnAction({}, {}, {TEXT("cancelled"), {}, {}, {}});
        if (Next != EDriver::Agent)
        {
            Speed = 1;
            Accumulator = 0;
        }
        ClearInput();
        Lease = FGuid::NewGuid().ToString(EGuidFormats::Digits);
        Driver = Next;
        if (Video)
            Video->SetHuman(Driver == EDriver::Remote);
        Events.Append(Tick, {TEXT("handoff"), DriverName(), {}, {}});
    }

    void SetHeld(uint8 Mask)
    {
        Pending |= Mask & ~Held;
        Held = Mask;
    }

    FObject Stamp(FObject Data = MakeShared<FJsonObject>()) const
    {
        Data->SetNumberField(TEXT("tick"), Tick);
        Data->SetNumberField(TEXT("seq"), Events.Sequence());
        Data->SetStringField(TEXT("driver"), DriverName());
        return Data;
    }

    void Step()
    {
        uint8 Input = Held | Pending;
        ++Tick;
        FEvent Steered;
        if (Driver == EDriver::Agent && Steer.IsRunning())
        {
            FHumanInput Look;
            Input |= Steer.Step(World, FEase(Rate), Look, Steered);
            if (World.SupportsFirstPerson())
                World.HumanInput(Look);
        }
        Hands.Hold(Steer.Keys());
        if (Driver == EDriver::Remote && World.SupportsFirstPerson())
            World.HumanInput({Human.DX, Human.DY, static_cast<uint16>(Human.Aux | PendingAux)});
        Human.DX = Human.DY = PendingAux = 0;
        Events.Append(Tick, World.Step(Input));
        Events.Append(Tick, Steered);
        Events.Append(Tick, Hands.Step());
        Events.Append(Tick, Feet.Step());
        if (Lab)
            Lab->OnStep(Input);
        Pending = 0;
    }

    void ResetLab()
    {
        if (Lab)
        {
            if (auto Failure = Lab->Pump(true); Failure && Channel.IsReady())
                Channel.Send(Failure.ToSharedRef());
            Lab.Reset();
        }
        Speed = 1;
    }

    TSharedPtr<FJsonObject> Develop(const FString& Op, const FJsonObject& Args, int64 Request, bool bOwns)
    {
        if (!Lab || !Channel.IsLab())
            return Error(TEXT("unsupported"));
        if ((Op == TEXT("pace") || Op == TEXT("step") || Op == TEXT("restore") || Op == TEXT("tune")) && !bOwns)
            return Error(TEXT("stale_lease"));
        if (Op == TEXT("pace"))
        {
            int32 NewSpeed;
            if (!Args.TryGetNumberField(TEXT("speed"), NewSpeed) || NewSpeed < 0 || NewSpeed > 32)
                return Error(TEXT("invalid_arguments"));
            Speed = NewSpeed;
            Accumulator = 0;
            return Success(Stamp());
        }
        if (Op == TEXT("step"))
        {
            if (Speed != 0)
                return Error(TEXT("not_paused"));
            int32 Count;
            if (!Args.TryGetNumberField(TEXT("ticks"), Count) || Count < 1 || Count > 600)
                return Error(TEXT("invalid_arguments"));
            while (Count--)
                Step();
            return Success(Stamp());
        }
        auto Data = MakeShared<FJsonObject>();
        const FString Reason = Lab->Execute(Op, Args, Request, Data);
        if (!Reason.IsEmpty())
            return Error(Reason);
        if (Op == TEXT("record"))
        {
            Events.Append(Tick, Steer.End(TEXT("interrupted"))); // A tape holds buttons, not view motion.
            Hands.LetGo();
        }
        if (Op == TEXT("branch") || Op == TEXT("replay"))
            return nullptr;
        if (Op == TEXT("restore"))
            Handoff(EDriver::Agent);
        if (Op == TEXT("tune"))
            Events.Append(Tick, {TEXT("rules_updated"), {}, {}, {}});
        return Success(Stamp(Data));
    }

    void StartAudio()
    {
        if (bEnableAudio && !Audio)
            Audio = MakeUnique<FAudio>(bSuppliedAudio);
    }

    TSharedPtr<FJsonObject> Dispatch(const FJsonObject& Message)
    {
        StartAudio();
        FString Op, Role, Credential;
        const TSharedPtr<FJsonObject>* Params;
        if (!Message.TryGetStringField(TEXT("op"), Op) || !Message.TryGetStringField(TEXT("role"), Role) ||
            !Message.TryGetObjectField(TEXT("args"), Params))
            return Error(TEXT("invalid_request"));
        const FJsonObject& Args = **Params;
        Args.TryGetStringField(TEXT("lease"), Credential);
        const bool bPlayer = Role == TEXT("player");
        const bool bHuman = Role == TEXT("human");
        const bool bDebug = Role == TEXT("inspector") || Role == TEXT("developer");
        if (!Lab && Channel.IsLab() && World.Simulation() && FParse::Param(FCommandLine::Get(), TEXT("PlayRelayLab")))
            Lab = MakeUnique<FLab>(*World.Simulation(), Mechanics);
        if (!bPlayer && !bHuman && !bDebug && Role != TEXT("spectator"))
            return Error(TEXT("forbidden"));
        if (Op == TEXT("audio"))
        {
            if (!bHuman && Role != TEXT("spectator"))
                return Error(TEXT("forbidden"));
            if (!Audio)
                return Error(TEXT("unsupported"));
            auto Data = MakeShared<FJsonObject>();
            const FString Reason = Audio->Read(Args, *Data);
            return Reason.IsEmpty() ? Success(Data) : Error(Reason);
        }
        if (Op == TEXT("describe"))
        {
            auto Info = Mechanics.Describe(Game, Rate);
            TArray<TSharedPtr<FJsonValue>> Caps;
            for (const TCHAR* Cap : {TEXT("play"), TEXT("events"), TEXT("takeover")})
                Caps.Add(MakeShared<FJsonValueString>(Cap));
            if (World.SupportsFirstPerson())
                for (const TCHAR* Cap : {TEXT("first_person"), TEXT("steer")})
                    Caps.Add(MakeShared<FJsonValueString>(Cap));
            if (FHands::IsAvailable())
            {
                Caps.Add(MakeShared<FJsonValueString>(TEXT("keys")));
                FHands::Describe(*Info);
            }
            if (Video && Video->IsBound())
                Caps.Add(MakeShared<FJsonValueString>(TEXT("frame")));
            if (Audio && Audio->IsBound())
                Caps.Add(MakeShared<FJsonValueString>(TEXT("audio")));
            if (bDebug)
                Caps.Add(MakeShared<FJsonValueString>(TEXT("profile")));
            if (Lab && Role == TEXT("developer"))
                for (const TCHAR* Cap : {TEXT("checkpoint"), TEXT("branch"), TEXT("record"), TEXT("replay"), TEXT("tune"), TEXT("pace")})
                    Caps.Add(MakeShared<FJsonValueString>(Cap));
            Info->SetArrayField(TEXT("capabilities"), MoveTemp(Caps));
            return Success(Info);
        }
        if (Op == TEXT("observe"))
        {
            auto Snapshot = Stamp(World.Observe());
            // Nearest first. The controller itself keeps the full list, so a far target is not lost on the way.
            const TArray<TSharedPtr<FJsonValue>>* Recalled;
            if (Snapshot->TryGetArrayField(TEXT("recalled"), Recalled) && Recalled->Num() > 16)
                Snapshot->SetArrayField(TEXT("recalled"), TArray<TSharedPtr<FJsonValue>>(Recalled->GetData(), 16));
            Snapshot->RemoveField(TEXT("lease"));
            Snapshot->SetBoolField(TEXT("steering"), Steer.IsRunning());
            if ((bPlayer || Role == TEXT("developer")) && Driver == EDriver::Agent)
                Snapshot->SetStringField(TEXT("lease"), Lease);
            return Success(Snapshot);
        }
        if (Op == TEXT("events"))
        {
            int64 After;
            if (!Args.TryGetNumberField(TEXT("after"), After) || After < 0 || After > Events.Sequence())
                return Error(TEXT("invalid_cursor"));
            return Success(Stamp(Events.After(After, bDebug)));
        }
        if (Op == TEXT("inspect") && bDebug)
        {
            auto Report = Stamp(World.Inspect());
            Report->SetNumberField(TEXT("speed"), Speed);
            if (Lab)
            {
                Report->SetNumberField(TEXT("revision"), Lab->Revision());
                Report->SetBoolField(TEXT("recording"), Lab->IsRecording());
                Report->SetBoolField(TEXT("simulating"), Lab->IsRunning());
            }
            return Success(Report);
        }
        if (Op == TEXT("profile") && bDebug)
        {
            auto Report = Profile.Report();
            if (Video && Video->IsBound())
                Report->SetObjectField(TEXT("video"), Video->Report());
            return Success(Stamp(Report));
        }
        if (Role == TEXT("developer"))
            return Develop(Op, Args, static_cast<int64>(Message.GetNumberField(TEXT("id"))),
                           Driver == EDriver::Agent && Lease == Credential);
        if (bHuman)
        {
            if (Driver == EDriver::Local)
                return Error(TEXT("local_control"));
            if (Op == TEXT("takeover"))
            {
                Handoff(EDriver::Remote);
                auto Taken = Stamp();
                Taken->SetStringField(TEXT("lease"), Lease);
                return Success(Taken);
            }
            if (Driver != EDriver::Remote || Credential != Lease)
                return Error(TEXT("stale_lease"));
            if (Op == TEXT("release"))
            {
                Handoff(EDriver::Agent);
                return Success(Stamp());
            }
            if (Op == TEXT("input"))
            {
                uint8 Mask;
                int32 DX, DY, Aux;
                if (!ReadButtons(Args, Mask) || !OptionalInt(Args, TEXT("dx"), -2048, 2048, DX) ||
                    !OptionalInt(Args, TEXT("dy"), -2048, 2048, DY) || !OptionalInt(Args, TEXT("aux"), 0, 65535, Aux))
                    return Error(TEXT("invalid_arguments"));
                if ((DX || DY || Aux) && !World.SupportsFirstPerson())
                    return Error(TEXT("unsupported"));
                Human.DX = FMath::Clamp(Human.DX + DX, -2048, 2048);
                Human.DY = FMath::Clamp(Human.DY + DY, -2048, 2048);
                PendingAux |= Aux & ~Human.Aux;
                Human.Aux = static_cast<uint16>(Aux);
                SetHeld(Mask);
                Expires = FPlatformTime::Seconds() + 0.4;
                return Success(Stamp());
            }
        }
        if (bPlayer && Op == TEXT("steer"))
        {
            if (Driver != EDriver::Agent || Lease != Credential)
                return Error(TEXT("stale_lease"));
            // The journal holds buttons, not view motion. Refuse rather than record a tape that cannot replay.
            // Without a first-person view there is nothing to turn, but every game has keys.
            const bool bKeys = Args.HasField(TEXT("hold"));
            const bool bOnlyKeys = bKeys && !Args.HasField(TEXT("move")) && !Args.HasField(TEXT("turn")) &&
                                   !Args.HasField(TEXT("pitch")) && !Args.HasField(TEXT("face"));
            if ((!World.SupportsFirstPerson() && !bOnlyKeys) || (bKeys && !FHands::IsAvailable()) ||
                (Lab && Lab->IsRecording()))
                return Error(TEXT("unsupported"));
            const auto Snapshot = World.Observe();
            if (World.IsInputBlocked() || FSteer::InMenu(*Snapshot))
                return Error(TEXT("input_blocked"));
            const FString Problem = Steer.Problem();
            if (const FString Reason = Steer.Request(Args, *Snapshot); !Reason.IsEmpty())
                return Error(Reason, Stamp());
            FString Goal;
            if (Snapshot->TryGetStringField(TEXT("goal"), Goal) && !Goal.IsEmpty())
            {
                World.Cancel();
                Events.Append(Tick, {TEXT("cancelled"), Goal, {}, {}});
            }
            auto Receipt = Stamp();
            Receipt->SetStringField(TEXT("kind"), TEXT("started"));
            if (!Problem.IsEmpty()) // What the last wish ran into, before this one replaced it.
                Receipt->SetStringField(TEXT("problem"), Problem);
            return Success(Receipt);
        }
        if (bPlayer && (Op == TEXT("act") || Op == TEXT("cancel")))
        {
            if (Driver != EDriver::Agent || Lease != Credential)
                return Error(TEXT("stale_lease"));
            FEvent Event;
            FString Action, Target;
            if (Op == TEXT("cancel"))
            {
                Steer.Stop();
                World.Cancel();
                Hands.LetGo();
                Event.Kind = TEXT("cancelled");
            }
            else
            {
                if (!Args.TryGetStringField(TEXT("action"), Action))
                    return Error(TEXT("invalid_arguments"));
                Args.TryGetStringField(TEXT("target"), Target);
                if (Action == TEXT("press") && !Mechanics.Has(Action))
                {
                    // Not in the journal, so a tape could not replay it.
                    if (!FHands::IsAvailable() || (Lab && Lab->IsRecording()))
                        return Error(TEXT("unsupported"));
                    if (const FString Reason = Hands.Press(Target); !Reason.IsEmpty())
                        return Error(Reason, Stamp());
                    Feet = {}; // The next landing belongs to this move.
                    auto Receipt = Stamp();
                    Receipt->SetStringField(TEXT("kind"), TEXT("pressing"));
                    return Success(Receipt);
                }
                Event = Mechanics.Invoke(World, Action, Target);
                if (Event.Reason.IsEmpty())
                    Feet = {};
                // An action that takes time takes the controls. A shot or a door does not interrupt walking.
                if (Event.Kind == TEXT("started"))
                {
                    Events.Append(Tick, Steer.End(TEXT("replaced")));
                    Steer.Forget();
                }
            }
            Events.Append(Tick, Event);
            if (Lab)
                Lab->OnAction(Action, Target, Event);
            auto Receipt = Stamp();
            Receipt->SetStringField(TEXT("kind"), Event.Kind);
            return Event.Reason.IsEmpty() ? Success(Receipt) : Error(Event.Reason, Receipt);
        }
        return Error(TEXT("unsupported"));
    }

    void Advance(double DeltaSeconds, uint8 Local, bool bHandBack, bool bNativeInput)
    {
        if (Hands.IsTouching() && !(bNativeInput = Hands.SeesPerson()))
            Local = 0; // The game saw our own keys. Only the real devices know who else is there.
        if (bHandBack && Channel.IsReady())
        {
            Handoff(EDriver::Agent);
            bWaitForRelease = true;
        }
        if (!Local)
            bWaitForRelease = false;
        if ((bNativeInput || (Local && !bWaitForRelease)) && Driver != EDriver::Local)
            Handoff(EDriver::Local);
        if (Driver == EDriver::Local)
            SetHeld(Local);
        if (Driver == EDriver::Remote && (Held || Pending || Human.Aux || PendingAux || Human.DX || Human.DY) &&
            FPlatformTime::Seconds() >= Expires)
        {
            ClearInput();
            if (World.SupportsFirstPerson())
                World.Cancel();
            Events.Append(Tick, {TEXT("input_expired"), {}, {}, {}});
        }
        if (Channel.IsOpen() && !Channel.Read([this](const FJsonObject& Message) { return Dispatch(Message); }))
        {
            ResetLab();
            Audio.Reset();
            Video.Reset();
            Channel.Close();
            Handoff(EDriver::Local);
        }
        Accumulator += FMath::Clamp(DeltaSeconds, 0.0, 0.125) * Rate * Speed;
        while (Accumulator >= 1.0)
        {
            Accumulator -= 1.0;
            Step();
        }
        if (!Channel.IsOpen())
            return;
        if (Lab)
        {
            if (auto Reply = Lab->Pump(); Reply && !Channel.Send(Reply.ToSharedRef()))
                Channel.Close();
        }
        if (Channel.IsReady() && Events.Sequence() > Sent)
        {
            auto Notify = MakeShared<FJsonObject>();
            Sent = Events.Sequence();
            Notify->SetNumberField(TEXT("seq"), Sent);
            if (!Channel.Send(Notify))
                Channel.Close();
        }
        if (Channel.IsReady())
            StartAudio();
        if (Channel.IsReady() && Video && !Video->IsBound())
            Video->Bind(Channel.GetPort(), Channel.GetMediaToken());
        if (Video && Video->IsBound())
            Video->Pace(DeltaSeconds);
        if (!Channel.IsOpen() || !Channel.Flush())
        {
            ResetLab();
            Audio.Reset();
            Video.Reset();
            Channel.Close();
            Handoff(EDriver::Local);
        }
    }
};

FSession::FSession(FString Game, IWorld& World, int32 StepsPerSecond)
    : Impl(MakeUnique<FImpl>(MoveTemp(Game), World, StepsPerSecond)) {}

FSession::~FSession() { Impl->World.Cancel(); }

bool FSession::Register(FMechanic Mechanic)
{
    if (!Impl->Mechanics.Register(MoveTemp(Mechanic)))
        return false;
    Impl->ResetLab();
    return true;
}

bool FSession::Unregister(const FString& Id)
{
    if (!Impl->Mechanics.Remove(Id))
        return false;
    Impl->ResetLab();
    Impl->Handoff(Impl->Driver);
    Impl->Events.Append(Impl->Tick, {TEXT("mechanic_unloaded"), Id, {}, {}});
    return true;
}

bool FSession::Connect(const FString& Ticket, bool bGameAudio)
{
    const bool bVideo = FParse::Param(FCommandLine::Get(), TEXT("PlayRelayVideo")) && FApp::CanEverRender();
    if (!Impl->Channel.Open(Ticket, bVideo))
        return false;
    Impl->Sent = 0;
    Impl->bSuppliedAudio = bGameAudio;
    Impl->bEnableAudio = FParse::Param(FCommandLine::Get(), TEXT("PlayRelayAudio"));
    if (bVideo)
        Impl->Video = MakeUnique<FVideo>();
    Impl->Handoff(EDriver::Agent);
    return true;
}

bool FSession::SubmitAudio(TConstArrayView<int16> Stereo, int32 Rate)
{
    return Impl->Audio && Impl->Audio->Submit(Stereo, Rate);
}

void FSession::Tick(float DeltaSeconds, uint8 LocalButtons, bool bHandBack, bool bNativeInput)
{
    TRACE_CPUPROFILER_EVENT_SCOPE(PlayRelay_Tick);
    const double Start = FPlatformTime::Seconds();
    const bool bWasAttached = Impl->Channel.IsReady();
    Impl->Advance(DeltaSeconds, LocalButtons, bHandBack, bNativeInput);
    Impl->Profile.Sample(Start, FPlatformTime::Seconds());
    if (bWasAttached && !IsConnected() && FParse::Param(FCommandLine::Get(), TEXT("PlayRelayExitOnDisconnect")))
        FPlatformMisc::RequestExit(false);
}

bool FSession::IsConnected() const { return Impl->Channel.IsOpen(); }
bool FSession::IsAgent() const { return Impl->Driver == EDriver::Agent; }
}
