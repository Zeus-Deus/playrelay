#pragma once

#include "PlayRelaySimulation.h"

namespace PlayRelay
{
class FMechanics;

/** A journal contains boundary writes and actual input samples, never wall time or seat leases. */
class FLab
{
public:
    explicit FLab(ISimulation& World, const FMechanics& Registry) : Main(World), Mechanics(Registry) {}
    FString Execute(const FString& Op, const FJsonObject& Args, int64 Request, FObject Out);
    void OnAction(const FString& Action, const FString& Target, const FEvent& Outcome);
    void OnStep(uint8 Buttons);
    TSharedPtr<FJsonObject> Pump(bool bCancel = false);
    int64 Revision() const { return Generation; }
    bool IsRecording() const { return Active.IsValid(); }
    bool IsRunning() const { return Work.IsValid(); }

private:
    struct FWrite
    {
        int32 At;
        FString Action;
        FString Target;
        FEvent Outcome;
        uint64 Digest;
    };
    struct FTape
    {
        FSnapshot Start;
        TArray<FWrite> Writes;
        TArray<uint8> Buttons;
        TArray<uint64> Digests;
        uint64 Initial = 0;
        bool bOverflow = false;
    };
    struct FTask
    {
        int64 Request = 0;
        TUniquePtr<ISimulation> Copy;
        TSharedPtr<FTape> Log;
        bool bVerify = false;
        int32 Duration = 0;
        int32 Position = 0;
        int32 Write = 0;
        int32 FirstDifference = -1;
        int32 ChangedOutcome = -1;
        TArray<TSharedPtr<FJsonValue>> Outcomes;
    };
    ISimulation& Main;
    const FMechanics& Mechanics;
    int64 Generation = 0;
    TMap<FString, FSnapshot> Checkpoints;
    TMap<FString, TSharedPtr<FTape>> Recordings;
    TSharedPtr<FTape> Active;
    TUniquePtr<FTask> Work;
    FString StartTask(const FString& Op, const FString& Name, const FJsonObject& Args, int64 Request);
    void ApplyWrite(const FWrite& Entry);
};
}
