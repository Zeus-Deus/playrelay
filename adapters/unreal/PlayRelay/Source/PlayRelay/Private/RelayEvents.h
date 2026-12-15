#pragma once

#include "PlayRelay.h"

namespace PlayRelay
{
class FEvents
{
public:
    void Append(int64 Tick, const FEvent& Event);
    FObject After(int64 Cursor, bool bDiagnostics) const;
    int64 Sequence() const { return Last; }

private:
    struct FRow
    {
        int64 Tick;
        FEvent Event;
    };
    static constexpr int32 Capacity = 256;
    int64 Last = 0;
    FRow Rows[Capacity];
};
}
