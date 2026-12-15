#include "RelayChannel.h"

#include "IPAddress.h"
#include "Misc/FileHelper.h"
#include "Policies/CondensedJsonPrintPolicy.h"
#include "Serialization/JsonSerializer.h"
#include "Sockets.h"
#include <cstring>

namespace PlayRelay
{
static constexpr int32 RequestLimit = 64 * 1024;
static constexpr int32 ResponseLimit = 2 * 1024 * 1024;

static TSharedPtr<FJsonObject> Parse(const FString& Text)
{
    TSharedPtr<FJsonObject> Result;
    return FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Text), Result) ? Result : nullptr;
}

bool FChannel::Open(const FString& Ticket)
{
    if (IsOpen() || Ticket.IsEmpty() || IFileManager::Get().FileSize(*Ticket) > 1024)
        return false;
    FString Text;
    if (!FFileHelper::LoadFileToString(Text, *Ticket))
        return false;
    const auto Config = Parse(Text);
    int32 Version, Port;
    FString Role, Token;
    if (!Config || !Config->TryGetNumberField(TEXT("v"), Version) || Version != 1 ||
        !Config->TryGetNumberField(TEXT("port"), Port) || Port < 1 || Port > 65535 ||
        !Config->TryGetStringField(TEXT("role"), Role) || Role != TEXT("adapter") ||
        !Config->TryGetStringField(TEXT("token"), Token) || Token.Len() != 64)
        return false;
    ISocketSubsystem* Sockets = ISocketSubsystem::Get(PLATFORM_SOCKETSUBSYSTEM);
    if (!Sockets)
        return false;
    const auto Endpoint = Sockets->CreateInternetAddr(FNetworkProtocolTypes::IPv4);
    Endpoint->SetLoopbackAddress();
    Endpoint->SetPort(Port);
    Socket = Sockets->CreateUniqueSocket(NAME_Stream, TEXT("PlayRelay"), FNetworkProtocolTypes::IPv4);
    if (!Socket || !Socket->SetNonBlocking(true))
    {
        Close();
        return false;
    }
    Socket->SetNoDelay(true);
    if (!Socket->Connect(*Endpoint))
    {
        const auto Error = Sockets->GetLastErrorCode();
        if (Error != SE_EWOULDBLOCK && Error != SE_EINPROGRESS)
        {
            Close();
            return false;
        }
    }
    Deadline = FPlatformTime::Seconds() + 3.0;
    auto Hello = MakeShared<FJsonObject>();
    Hello->SetStringField(TEXT("op"), TEXT("attach"));
    Hello->SetStringField(TEXT("token"), Token);
    Hello->SetObjectField(TEXT("args"), MakeShared<FJsonObject>());
    return Send(Hello);
}

void FChannel::Close()
{
    Socket.Reset();
    In.Reset();
    Out.Reset();
    Offset = 0;
    bReady = bLab = false;
}

bool FChannel::Read(TFunctionRef<TSharedPtr<FJsonObject>(const FJsonObject&)> Dispatch)
{
    if (!bReady && FPlatformTime::Seconds() > Deadline)
        return false;
    if (In.Num() < RequestLimit && Socket->Wait(ESocketWaitConditions::WaitForRead, FTimespan::Zero()))
    {
        uint8 Bytes[16384];
        int32 Count = 0;
        if (!Socket->Recv(Bytes, sizeof(Bytes), Count) || Count <= 0)
            return false;
        In.Append(Bytes, Count);
    }
    int32 Used = 0;
    for (int32 Budget = 8; Budget && Used < In.Num(); --Budget)
    {
        const uint8* Data = In.GetData() + Used;
        const uint8* End = static_cast<const uint8*>(std::memchr(Data, '\n', In.Num() - Used));
        if (!End)
            break;
        const int32 Size = static_cast<int32>(End - Data);
        if (Size >= RequestLimit)
            return false;
        const FUTF8ToTCHAR Converted(reinterpret_cast<const ANSICHAR*>(Data), Size);
        const auto Message = Parse(FString(Converted.Length(), Converted.Get()));
        Used += Size + 1;
        int32 Version;
        if (!Message || !Message->TryGetNumberField(TEXT("v"), Version) || Version != 1)
            return false;
        if (!bReady)
        {
            const TSharedPtr<FJsonObject>* Result;
            if (!Message->TryGetObjectField(TEXT("result"), Result) || !(*Result)->TryGetBoolField(TEXT("lab"), bLab))
                return false;
            bReady = true;
            continue;
        }
        int64 Id;
        if (!Message->TryGetNumberField(TEXT("id"), Id) || Id < 1)
            return false;
        auto Response = Dispatch(*Message);
        if (!Response)
            continue;
        Response->SetNumberField(TEXT("id"), Id);
        if (!Send(Response.ToSharedRef()))
            return false;
    }
    In.RemoveAt(0, Used, EAllowShrinking::No);
    return In.Num() < RequestLimit || In.Contains('\n');
}

bool FChannel::Send(const FObject& Message)
{
    Message->SetNumberField(TEXT("v"), 1);
    FString Text;
    auto Writer = TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Text);
    if (!FJsonSerializer::Serialize(Message, Writer))
        return false;
    const FTCHARToUTF8 Bytes(*Text);
    if (Bytes.Length() >= ResponseLimit || Out.Num() + Bytes.Length() >= 2 * ResponseLimit)
        return false;
    Out.Append(reinterpret_cast<const uint8*>(Bytes.Get()), Bytes.Length());
    Out.Add('\n');
    return true;
}

bool FChannel::Flush()
{
    if (IsBackedUp() && Socket->Wait(ESocketWaitConditions::WaitForWrite, FTimespan::Zero()))
    {
        int32 Sent = 0;
        if (!Socket->Send(Out.GetData() + Offset, Out.Num() - Offset, Sent))
            return ISocketSubsystem::Get(PLATFORM_SOCKETSUBSYSTEM)->GetLastErrorCode() == SE_EWOULDBLOCK;
        Offset += Sent;
        if (Offset == Out.Num())
        {
            Out.Reset();
            Offset = 0;
        }
    }
    return true;
}
}
