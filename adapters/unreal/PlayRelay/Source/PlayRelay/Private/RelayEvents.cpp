#include "RelayEvents.h"

#include "Dom/JsonValue.h"

namespace PlayRelay
{
void FEvents::Append(int64 Tick, const FEvent& Event)
{
    // An agent may ask again until the game accepts. The same answer twice in a row is no news.
    const FEvent& Before = Rows[(Last + Capacity - 1) % Capacity].Event;
    const bool bRepeated = Event.Kind == TEXT("refused") && Before.Kind == Event.Kind &&
                           Before.Target == Event.Target && Before.Reason == Event.Reason;
    if (!Event.Kind.IsEmpty() && !bRepeated)
    {
        Rows[Last % Capacity] = {Tick, Event};
        ++Last;
    }
}

FObject FEvents::After(int64 Cursor, bool bDiagnostics) const
{
    TArray<TSharedPtr<FJsonValue>> Events;
    for (int64 Index = FMath::Max(Cursor, Last - Capacity); Index < Last; ++Index)
    {
        const FRow& Row = Rows[Index % Capacity];
        auto Item = MakeShared<FJsonObject>();
        Item->SetNumberField(TEXT("seq"), Index + 1);
        Item->SetNumberField(TEXT("tick"), Row.Tick);
        Item->SetStringField(TEXT("kind"), Row.Event.Kind);
        if (!Row.Event.Target.IsEmpty())
            Item->SetStringField(TEXT("target"), Row.Event.Target);
        if (!Row.Event.Reason.IsEmpty())
            Item->SetStringField(TEXT("reason"), Row.Event.Reason);
        if (bDiagnostics && !Row.Event.Route.IsEmpty())
            Item->SetStringField(TEXT("route"), Row.Event.Route);
        Events.Add(MakeShared<FJsonValueObject>(Item));
    }
    auto Out = MakeShared<FJsonObject>();
    Out->SetBoolField(TEXT("lost"), Cursor < Last - Capacity);
    Out->SetArrayField(TEXT("events"), MoveTemp(Events));
    return Out;
}
}
