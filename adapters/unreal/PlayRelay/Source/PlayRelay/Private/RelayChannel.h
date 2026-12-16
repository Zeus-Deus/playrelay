#pragma once

#include "PlayRelay.h"
#include "SocketSubsystem.h"

namespace PlayRelay
{
FUniqueSocket ConnectLoopback(ISocketSubsystem& Sockets, int32 Port);

class FChannel
{
public:
    bool Open(const FString& Ticket, bool bVideo);
    bool Read(TFunctionRef<TSharedPtr<FJsonObject>(const FJsonObject&)> Dispatch);
    bool Send(const FObject& Message);
    bool Flush();
    bool IsOpen() const { return Socket.IsValid(); }
    bool IsReady() const { return IsOpen() && bReady; }
    bool IsLab() const { return bLab; }
    const FString& GetMediaToken() const { return MediaToken; }
    int32 GetPort() const { return Port; }
    void Close();

private:
    FUniqueSocket Socket;
    FString MediaToken;
    int32 Port = 0;
    TArray<uint8> In;
    TArray<uint8> Out;
    int32 Offset = 0;
    double Deadline = 0;
    bool bReady = false;
    bool bLab = false;
};
}
