#include "RelayLab.h"

#include "Dom/JsonValue.h"
#include "HAL/PlatformTime.h"
#include "RelayMechanics.h"

namespace PlayRelay
{
static constexpr int32 MaxTicks = 216000;
static constexpr int32 MaxWrites = 8192;

static FString Hex(uint64 Value)
{
    return FString::Printf(TEXT("%016llx"), static_cast<unsigned long long>(Value));
}

static bool ApplyChanges(ISimulation& World, const FJsonObject& Args)
{
    const TArray<TSharedPtr<FJsonValue>>* Items;
    if (!Args.TryGetArrayField(TEXT("changes"), Items) || Items->IsEmpty() || Items->Num() > 16)
        return false;
    TMap<FString, int32> Changes;
    for (const auto& Item : *Items)
    {
        const TSharedPtr<FJsonObject>* Rule;
        FString Key;
        int32 Value;
        if (!Item->TryGetObject(Rule) || !(*Rule)->TryGetStringField(TEXT("key"), Key) ||
            !(*Rule)->TryGetNumberField(TEXT("value"), Value) || Changes.Contains(Key))
            return false;
        Changes.Add(Key, Value);
    }
    return World.Configure(Changes);
}

FString FLab::Execute(const FString& Op, const FJsonObject& Args, int64 Request, FObject Out)
{
    FString Name;
    Args.TryGetStringField(TEXT("name"), Name);
    if (Op == TEXT("branch") || Op == TEXT("replay"))
        return StartTask(Op, Name, Args, Request);
    if (Op == TEXT("finish"))
    {
        if (!Active)
            return TEXT("not_recording");
        auto Completed = MoveTemp(Active);
        if (Completed->bOverflow)
            return TEXT("recording_limit");
        Out->SetNumberField(TEXT("ticks"), Completed->Buttons.Num());
        Out->SetNumberField(TEXT("writes"), Completed->Writes.Num());
    }
    else if (!Main.Idle())
        return TEXT("not_idle");
    else if (Op == TEXT("record"))
    {
        if (Active)
            return TEXT("recording");
        if (!Recordings.Contains(Name) && Recordings.Num() >= 4)
            return TEXT("recording_limit");
        Active = MakeShared<FTape>();
        Active->Start = Main.Save();
        Active->Initial = Main.Digest();
        Recordings.Add(Name, Active);
    }
    else if (Op == TEXT("checkpoint"))
    {
        if (!Checkpoints.Contains(Name) && Checkpoints.Num() >= 16)
            return TEXT("checkpoint_limit");
        Checkpoints.Add(Name, Main.Save());
    }
    else if (Op == TEXT("restore"))
    {
        if (Active)
            return TEXT("recording");
        FSnapshot* Saved = Checkpoints.Find(Name);
        if (!Saved)
            return TEXT("missing_checkpoint");
        Saved->Restore();
        ++Generation;
    }
    else if (Op == TEXT("tune"))
    {
        if (Active)
            return TEXT("recording");
        int64 Expected;
        if (!Args.TryGetNumberField(TEXT("revision"), Expected) || Expected != Generation)
            return TEXT("revision_conflict");
        auto Candidate = Main.Save().Fork();
        if (!ApplyChanges(*Candidate, Args) || !ApplyChanges(Main, Args))
            return TEXT("invalid_rules");
        ++Generation;
    }
    else
        return TEXT("unsupported");
    Out->SetNumberField(TEXT("revision"), Generation);
    Out->SetStringField(TEXT("digest"), Hex(Main.Digest()));
    return {};
}

void FLab::OnAction(const FString& Action, const FString& Target, const FEvent& Outcome)
{
    if (!Active || Active->bOverflow)
        return;
    if (Active->Writes.Num() == MaxWrites)
    {
        Active->bOverflow = true;
        return;
    }
    Active->Writes.Add({Active->Buttons.Num(), Action, Target, Outcome, Main.Digest()});
}

void FLab::OnStep(uint8 Buttons)
{
    if (!Active || Active->bOverflow)
        return;
    if (Active->Buttons.Num() == MaxTicks)
    {
        Active->bOverflow = true;
        return;
    }
    Active->Buttons.Add(Buttons);
    Active->Digests.Add(Main.Digest());
}

FString FLab::StartTask(const FString& Op, const FString& Name, const FJsonObject& Args, int64 Request)
{
    if (Work)
        return TEXT("busy");
    auto Plan = MakeUnique<FTask>();
    Plan->Request = Request;
    Plan->bVerify = Op == TEXT("replay");
    if (Plan->bVerify)
    {
        auto* Log = Recordings.Find(Name);
        if (!Log || *Log == Active || (*Log)->bOverflow)
            return TEXT("missing_recording");
        Plan->Log = *Log;
        Plan->Copy = Plan->Log->Start.Fork();
        Plan->Duration = Plan->Log->Buttons.Num();
    }
    else
    {
        const auto* Saved = Checkpoints.Find(Name);
        if (!Saved)
            return TEXT("missing_checkpoint");
        Plan->Copy = Saved->Fork();
        Plan->Log = MakeShared<FTape>();
        const TArray<TSharedPtr<FJsonValue>>* Steps;
        if (!Args.TryGetArrayField(TEXT("steps"), Steps) || Steps->Num() > 64)
            return TEXT("invalid_arguments");
        for (const auto& Item : *Steps)
        {
            const TSharedPtr<FJsonObject>* Step;
            FString Action, Target;
            int32 Ticks;
            if (!Item->TryGetObject(Step) || !(*Step)->TryGetStringField(TEXT("action"), Action) ||
                !(*Step)->TryGetNumberField(TEXT("ticks"), Ticks) || Ticks < 0 || Ticks > 3600)
                return TEXT("invalid_arguments");
            (*Step)->TryGetStringField(TEXT("target"), Target);
            Plan->Log->Writes.Add({Plan->Duration, Action, Target, {}, 0});
            Plan->Duration += Ticks;
        }
        if (Plan->Duration > MaxTicks)
            return TEXT("branch_limit");
    }
    if (Args.HasField(TEXT("changes")) && !ApplyChanges(*Plan->Copy, Args))
        return TEXT("invalid_rules");
    if (Plan->bVerify && Plan->Copy->Digest() != Plan->Log->Initial)
        Plan->FirstDifference = 0;
    Work = MoveTemp(Plan);
    return {};
}

void FLab::ApplyWrite(const FWrite& Entry)
{
    FEvent Outcome;
    if (Entry.Action.IsEmpty())
    {
        Work->Copy->Cancel();
        Outcome.Kind = TEXT("cancelled");
    }
    else
        Outcome = Mechanics.Invoke(*Work->Copy, Entry.Action, Entry.Target);
    if (Work->bVerify)
    {
        const bool bChanged = Outcome.Kind != Entry.Outcome.Kind || Outcome.Reason != Entry.Outcome.Reason ||
                              Outcome.Target != Entry.Outcome.Target;
        if (Work->ChangedOutcome < 0 && bChanged)
            Work->ChangedOutcome = Work->Position;
        if (Work->FirstDifference < 0 && (bChanged || Work->Copy->Digest() != Entry.Digest))
            Work->FirstDifference = Work->Position;
    }
    if (Work->Outcomes.Num() < 128)
    {
        auto Item = MakeShared<FJsonObject>();
        Item->SetNumberField(TEXT("at"), Entry.At);
        Item->SetStringField(TEXT("action"), Entry.Action.IsEmpty() ? TEXT("cancel") : Entry.Action);
        Item->SetStringField(TEXT("target"), Entry.Target);
        Item->SetStringField(TEXT("kind"), Outcome.Kind);
        Item->SetStringField(TEXT("reason"), Outcome.Reason);
        Work->Outcomes.Add(MakeShared<FJsonValueObject>(Item));
    }
}

TSharedPtr<FJsonObject> FLab::Pump(bool bCancel)
{
    if (!Work)
        return nullptr;
    auto Reply = MakeShared<FJsonObject>();
    Reply->SetNumberField(TEXT("id"), Work->Request);
    if (bCancel)
    {
        auto Failure = MakeShared<FJsonObject>();
        Failure->SetStringField(TEXT("code"), TEXT("mechanics_changed"));
        Reply->SetObjectField(TEXT("error"), Failure);
        Work.Reset();
        return Reply;
    }
    const FTape& Log = *Work->Log;
    const double Deadline = FPlatformTime::Seconds() + 0.0008;
    do
    {
        if (Log.Writes.IsValidIndex(Work->Write) && Log.Writes[Work->Write].At == Work->Position)
        {
            ApplyWrite(Log.Writes[Work->Write++]);
            continue;
        }
        if (Work->Position == Work->Duration)
        {
            auto Result = MakeShared<FJsonObject>();
            Result->SetNumberField(TEXT("ticks"), Work->Position);
            Result->SetNumberField(TEXT("writes"), Work->Write);
            Result->SetBoolField(TEXT("truncated"), Work->Write > Work->Outcomes.Num());
            Result->SetArrayField(TEXT("outcomes"), MoveTemp(Work->Outcomes));
            Result->SetStringField(TEXT("digest"), Hex(Work->Copy->Digest()));
            Result->SetObjectField(TEXT("state"), Work->Copy->Observe());
            if (Work->bVerify)
            {
                Result->SetBoolField(TEXT("matches"), Work->FirstDifference < 0);
                Result->SetNumberField(TEXT("first_divergence"), Work->FirstDifference);
                Result->SetNumberField(TEXT("first_changed_outcome"), Work->ChangedOutcome);
            }
            Reply->SetObjectField(TEXT("result"), Result);
            Work.Reset();
            return Reply;
        }
        const int32 Index = Work->Position++;
        Work->Copy->Step(Work->bVerify ? Log.Buttons[Index] : 0);
        if (Work->bVerify && Work->FirstDifference < 0 && Work->Copy->Digest() != Log.Digests[Index])
            Work->FirstDifference = Work->Position;
    } while (FPlatformTime::Seconds() < Deadline);
    return nullptr;
}
}
