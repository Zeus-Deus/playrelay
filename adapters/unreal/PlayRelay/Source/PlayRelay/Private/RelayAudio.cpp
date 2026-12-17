#include "RelayAudio.h"

#include "AudioDevice.h"
#include "Dom/JsonObject.h"
#include "Engine/Engine.h"
#include "Engine/GameViewportClient.h"
#include "Engine/World.h"
#include "ISubmixBufferListener.h"
#include "Misc/Base64.h"
#include "Misc/ScopeTryLock.h"
#include "Sound/SoundSubmix.h"

namespace PlayRelay
{
class FRelayMix final : public ISubmixBufferListener
{
public:
    const FString& GetListenerName() const override
    {
        static const FString Name(TEXT("PlayRelay"));
        return Name;
    }

    void OnNewSubmixBuffer(const USoundSubmix*, float* Data, int32 Count, int32 Channels,
                           int32 Rate, double) override
    {
        if (!Data || Channels < 1 || Channels > 8 || Count <= 0 || Count % Channels)
            return;
        Append(Count / Channels, Rate, [Data, Channels](int32 Index, int16& Left, int16& Right)
        {
            const float* In = Data + Index * Channels;
            float L = In[0], R = In[Channels > 1 ? 1 : 0];
            // UE 5.1/7.1: fold center and surrounds into the fronts, omit LFE.
            if (Channels == 6 || Channels == 8)
            {
                L += 0.7071f * In[2] + 0.5f * In[4];
                R += 0.7071f * In[2] + 0.5f * In[5];
                if (Channels == 8)
                {
                    L += 0.5f * In[6];
                    R += 0.5f * In[7];
                }
            }
            Left = Quantize(L);
            Right = Quantize(R);
        });
    }

    bool Submit(TConstArrayView<int16> Stereo, int32 Rate)
    {
        if (Stereo.Num() % 2 || Stereo.Num() > 2 * Capacity)
            return false;
        return Append(Stereo.Num() / 2, Rate, [Stereo](int32 Index, int16& Left, int16& Right)
        {
            Left = Stereo[Index * 2];
            Right = Stereo[Index * 2 + 1];
        });
    }

    bool Snapshot(int64 After, FJsonObject& Out)
    {
        int64 Number;
        int32 Rate;
        TArray<uint8> Bytes;
        Bytes.Reserve(Capacity * 4);
        {
            FScopeTryLock Lock(&Mutex);
            if (!Lock.IsLocked() || After >= End || FPlatformTime::Seconds() - Last > 0.25)
                return false;
            Number = End;
            Rate = SampleRate;
            const int32 Count = static_cast<int32>(FMath::Min<int64>(End - After, Available));
            const int32 First = (End - Count) % Capacity;
            const int32 Head = FMath::Min(Count, Capacity - First);
            Bytes.Append(Pcm + First * 4, Head * 4);
            Bytes.Append(Pcm, (Count - Head) * 4);
        }
        Out.SetNumberField(TEXT("number"), Number);
        Out.SetNumberField(TEXT("rate"), Rate);
        Out.SetNumberField(TEXT("channels"), 2);
        Out.SetStringField(TEXT("pcm"), FBase64::Encode(Bytes));
        return true;
    }

private:
    static constexpr int32 Capacity = 12000;
    FCriticalSection Mutex;
    uint8 Pcm[Capacity * 4];
    int64 End = 0;
    int32 SampleRate = 0;
    int32 Available = 0;
    double Last = 0;

    static int16 Quantize(float Value)
    {
        if (!FMath::IsFinite(Value))
            return 0;
        return static_cast<int16>(FMath::RoundToInt(FMath::Clamp(Value, -1.f, 1.f) * 32767.f));
    }

    // No waiting, allocation, logging or transport on the mixer thread. Readers
    // have independent frame cursors; a slow reader loses history, not latency.
    template <typename TSample>
    bool Append(int32 Count, int32 Rate, TSample Sample)
    {
        if (Count <= 0 || Rate < 8000 || Rate > 96000)
            return false;
        FScopeTryLock Lock(&Mutex);
        if (!Lock.IsLocked())
            return false;
        const double Now = FPlatformTime::Seconds();
        if (Rate != SampleRate || Now - Last > 0.125)
            Available = 0;
        SampleRate = Rate;
        Last = Now;
        const int32 Limit = Rate / 8;
        const int32 Keep = FMath::Min(Count, Limit);
        End += Count;
        Available = FMath::Min(Available + Keep, Limit);
        int32 Offset = (End - Keep) % Capacity;
        for (int32 I = Count - Keep; I < Count; ++I)
        {
            int16 L, R;
            Sample(I, L, R);
            uint8* Dest = Pcm + 4 * Offset;
            Dest[0] = static_cast<uint8>(L);
            Dest[1] = static_cast<uint8>(static_cast<uint16>(L) >> 8);
            Dest[2] = static_cast<uint8>(R);
            Dest[3] = static_cast<uint8>(static_cast<uint16>(R) >> 8);
            if (++Offset == Capacity)
                Offset = 0;
        }
        return true;
    }
};

FAudio::FAudio(bool bGameAudio) : bSupplied(bGameAudio), Mix(MakeShared<FRelayMix, ESPMode::ThreadSafe>())
{
    if (bSupplied || !GEngine || !GEngine->UseSound() || !GEngine->GameViewport)
        return;
    UWorld* World = GEngine->GameViewport->GetWorld();
    if (!World || World->WorldType != EWorldType::Game)
        return;
    Device = World->GetAudioDevice();
    if (Device)
    {
        USoundSubmix& Main = Device->GetMainSubmixObject();
        Submix = &Main;
        Device->RegisterSubmixBufferListener(Mix, Main);
    }
}

FAudio::~FAudio()
{
    if (Device && Submix.IsValid())
        Device->UnregisterSubmixBufferListener(Mix, *Submix.Get());
}

bool FAudio::Submit(TConstArrayView<int16> Stereo, int32 Rate)
{
    return bSupplied && Mix->Submit(Stereo, Rate);
}

FString FAudio::Read(const FJsonObject& Args, FJsonObject& Out)
{
    double After;
    if (Args.Values.Num() != 1 || !Args.HasTypedField<EJson::Number>(TEXT("after")) ||
        !Args.TryGetNumberField(TEXT("after"), After) || !FMath::IsFinite(After) || After < 0 ||
        After > 9007199254740991.0 || FMath::FloorToDouble(After) != After)
        return TEXT("invalid_arguments");
    if (!IsBound())
        return TEXT("unsupported");
    if (Frame != GFrameCounter)
    {
        Frame = GFrameCounter;
        Reads = 0;
    }
    if (Reads >= 2 || !Mix->Snapshot(static_cast<int64>(After), Out))
        return TEXT("not_ready");
    ++Reads;
    return {};
}
}

#if WITH_DEV_AUTOMATION_TESTS
#include "Misc/AutomationTest.h"

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FRelayAudioTest, "PlayRelay.Media.Audio",
    EAutomationTestFlags::ClientContext | EAutomationTestFlags::EngineFilter)

bool FRelayAudioTest::RunTest(const FString&)
{
    auto Mix = MakeShared<PlayRelay::FRelayMix, ESPMode::ThreadSafe>();
    FJsonObject Out;
    TArray<uint8> Bytes;
    const int16 Pair[] = {-32768, 32767};
    TestFalse(TEXT("No initial samples"), Mix->Snapshot(0, Out));
    TestFalse(TEXT("Odd sample count"), Mix->Submit(MakeArrayView(Pair, 1), 48000));
    TestFalse(TEXT("Invalid rate"), Mix->Submit(Pair, 7999));
    TArray<int16> Samples;
    Samples.SetNumZeroed(24000);
    TestTrue(TEXT("Full ring"), Mix->Submit(Samples, 96000));
    TestTrue(TEXT("Wrap"), Mix->Submit(Pair, 96000));
    TestTrue(TEXT("Late reader"), Mix->Snapshot(0, Out));
    TestEqual(TEXT("Bounded history"), Out.GetStringField(TEXT("pcm")).Len(), 64000);
    TestEqual(TEXT("Frame cursor"), Out.GetNumberField(TEXT("number")), 12001.0);
    TestTrue(TEXT("Independent cursor"), Mix->Snapshot(12000, Out));
    FBase64::Decode(Out.GetStringField(TEXT("pcm")), Bytes);
    TestTrue(TEXT("Little endian stereo"), Bytes == TArray<uint8>({0, 128, 255, 127}));
    TestFalse(TEXT("No repeats"), Mix->Snapshot(12001, Out));
    float Mono[] = {2.f, -2.f};
    Mix->OnNewSubmixBuffer(nullptr, Mono, 2, 1, 44100, 0.0);
    TestTrue(TEXT("Rate change"), Mix->Snapshot(0, Out));
    TestEqual(TEXT("Cursor survives format change"), Out.GetNumberField(TEXT("number")), 12003.0);
    FBase64::Decode(Out.GetStringField(TEXT("pcm")), Bytes);
    TestTrue(TEXT("Only new clipped mono"), Bytes == TArray<uint8>({255, 127, 255, 127, 1, 128, 1, 128}));
    return true;
}
#endif
