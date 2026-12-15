#pragma once

#include "PlayRelay.h"

namespace PlayRelay
{
class FProfile
{
public:
    void Sample(double Start, double End)
    {
        if (Previous > 0)
        {
            Frames[Count % Capacity] = (Start - Previous) * 1000;
            Controller[Count % Capacity] = (End - Start) * 1000000;
            ++Count;
        }
        Previous = Start;
    }

    FObject Report() const
    {
        const int32 Size = FMath::Min<int64>(Count, Capacity);
        auto Out = MakeShared<FJsonObject>();
        Out->SetNumberField(TEXT("samples"), Size);
        if (Size)
        {
            Out->SetObjectField(TEXT("frame_ms"), Summary(Frames, Size));
            Out->SetObjectField(TEXT("controller_us"), Summary(Controller, Size));
        }
        return Out;
    }

private:
    static constexpr int32 Capacity = 256;
    double Previous = 0;
    int64 Count = 0;
    double Frames[Capacity];
    double Controller[Capacity];

    static FObject Summary(const double* Values, int32 Size)
    {
        TArray<double, TInlineAllocator<Capacity>> Sorted(Values, Size);
        Sorted.Sort();
        auto Out = MakeShared<FJsonObject>();
        Out->SetNumberField(TEXT("p50"), Sorted[(Size - 1) / 2]);
        Out->SetNumberField(TEXT("p95"), Sorted[(Size * 95 - 1) / 100]);
        Out->SetNumberField(TEXT("max"), Sorted.Last());
        return Out;
    }
};
}
