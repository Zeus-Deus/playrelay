#pragma once

#include "PlayRelay.h"
#include "SocketSubsystem.h"

namespace PlayRelay
{
class FChannel
{
public:
    bool Open(const FString& Ticket);
    bool Read(TFunctionRef<TSharedPtr<FJsonObject>(const FJsonObject&)> Dispatch);
    bool Send(const FObject& Message);
    bool Flush();
    bool IsOpen() const { return Socket.IsValid(); }
    bool IsReady() const { return IsOpen() && bReady; }
    bool IsLab() const { return bLab; }
    bool IsBackedUp() const { return Out.Num() > Offset; }
    void Close();

private:
    FUniqueSocket Socket;
    TArray<uint8> In;
    TArray<uint8> Out;
    int32 Offset = 0;
    double Deadline = 0;
    bool bReady = false;
    bool bLab = false;
};
}
