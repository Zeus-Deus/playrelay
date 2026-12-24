#include "RelayTargets.h"

#include "Camera/PlayerCameraManager.h"
#include "Components/MeshComponent.h"
#include "Engine/World.h"
#include "EngineUtils.h"
#include "GameFramework/Pawn.h"
#include "GameFramework/PlayerController.h"
#include "PlayRelayPawn.h"
#include "UObject/StructOnScope.h"
#include "UObject/UnrealType.h"

namespace PlayRelay
{
static bool ValidName(const FString& Value)
{
    if (Value.IsEmpty() || Value.Len() > 64)
        return false;
    for (TCHAR Ch : Value)
        if (Ch > 127 || (!FChar::IsAlnum(Ch) && Ch != '_' && Ch != '-' && Ch != '.'))
            return false;
    return true;
}

static FString Marker(const AActor& Actor)
{
    FString Id;
    for (FName Tag : Actor.Tags)
    {
        FString Value = Tag.ToString();
        if (!Value.RemoveFromStart(TEXT("PlayRelay:")))
            continue;
        if (!Id.IsEmpty() || !ValidName(Value))
            return {};
        Id = Value.ToLower();
    }
    return Id;
}

static bool InFrame(const APlayerController& PC, const FVector& Point)
{
    int32 Width, Height;
    PC.GetViewportSize(Width, Height);
    if (Width > 0 && Height > 0)
    {
        FVector2D Pixel;
        return PC.ProjectWorldLocationToScreen(Point, Pixel) && Pixel.X >= 0 && Pixel.X < Width &&
               Pixel.Y >= 0 && Pixel.Y < Height;
    }
    // NullRHI has no viewport. Project with the active camera, not an omniscient radius.
    if (!IsValid(PC.PlayerCameraManager))
        return false;
    const FMinimalViewInfo& View = PC.PlayerCameraManager->GetCameraCacheView();
    const FVector Local = View.Rotation.UnrotateVector(Point - View.Location);
    const FVector4 Clip = View.CalculateProjectionMatrix().TransformFVector4(FVector4(Local.Y, Local.Z, Local.X, 1));
    return Clip.W > 0 && FMath::Abs(Clip.X) < Clip.W && FMath::Abs(Clip.Y) < Clip.W &&
           Clip.Z >= 0 && Clip.Z <= Clip.W;
}

static bool SightHit(const APawn& Pawn, const FVector& Point, FHitResult& Hit)
{
    auto* PC = Cast<APlayerController>(Pawn.GetController());
    if (!IsValid(PC))
        return false;
    FVector Eye;
    FRotator Rotation;
    PC->GetPlayerViewPoint(Eye, Rotation);
    FCollisionQueryParams Query(SCENE_QUERY_STAT(PlayRelayVisibility), false, &Pawn);
    if (!Pawn.GetWorld()->LineTraceSingleByChannel(Hit, Eye, Point, ECC_Visibility, Query))
        return false;
    const auto* Target = Hit.GetActor();
    if (!IsValid(Target) || Target->IsHidden() || !Target->HasActorBegunPlay() || PC->HiddenActors.Contains(Target))
        return false;
    auto* Mesh = Cast<UMeshComponent>(Hit.GetComponent());
    return Mesh && Mesh->IsVisible() && Mesh->ShouldRender() && Mesh->bRenderInMainPass &&
           !Mesh->bOnlyOwnerSee && !Mesh->bOwnerNoSee && !PC->HiddenPrimitiveComponents.Contains(Mesh);
}

bool VisibleHit(const APawn& Pawn, const FVector& Point, FHitResult& Hit)
{
    auto* PC = Cast<APlayerController>(Pawn.GetController());
    return IsValid(PC) && InFrame(*PC, Point) && SightHit(Pawn, Point, Hit);
}

bool ClearSight(const APawn& Pawn, const FVector& Point)
{
    auto* PC = Cast<APlayerController>(Pawn.GetController());
    if (!IsValid(PC) || !InFrame(*PC, Point))
        return false;
    FVector Eye;
    FRotator Rotation;
    PC->GetPlayerViewPoint(Eye, Rotation);
    const FCollisionQueryParams Query(SCENE_QUERY_STAT(PlayRelayVisibility), false, &Pawn);
    return !Pawn.GetWorld()->LineTraceTestByChannel(Eye, Point, ECC_Visibility, Query);
}

static bool InView(const APawn& Pawn, const AActor& Target)
{
    FHitResult Hit;
    return VisibleHit(Pawn, Target.GetActorLocation(), Hit) && Hit.GetActor() == &Target;
}

static bool InSight(const APawn& Pawn, const AActor& Target)
{
    FHitResult Hit;
    return SightHit(Pawn, Target.GetActorLocation(), Hit) && Hit.GetActor() == &Target;
}

// Only the game's public Blueprint-callable bool TryInteract(APawn*) is eligible.
// Neither the tag nor any request selects a method or supplies reflected values.
static UFunction* Interaction(AActor& Actor)
{
    UFunction* Fn = Actor.FindFunction(TEXT("TryInteract"));
    if (!Fn || !Fn->HasAllFunctionFlags(FUNC_Public | FUNC_BlueprintCallable) ||
        Fn->HasAnyFunctionFlags(FUNC_Static | FUNC_Net | FUNC_Exec | FUNC_Delegate | FUNC_BlueprintPure) ||
        Fn->NumParms != 2)
        return nullptr;
    auto* Result = CastField<FBoolProperty>(Fn->GetReturnProperty());
    TFieldIterator<FProperty> First(Fn);
    auto* Player = First ? CastField<FObjectProperty>(*First) : nullptr;
    if (!Result || !Player || Player->PropertyClass != APawn::StaticClass() ||
        !Player->HasAnyPropertyFlags(CPF_Parm) || Player->HasAnyPropertyFlags(CPF_OutParm | CPF_ReferenceParm))
        return nullptr;
    return Fn;
}

static bool TryInteract(AActor& Actor, APawn& Pawn)
{
    UFunction* Fn = Interaction(Actor);
    if (!Fn)
        return false;
    auto* Result = CastFieldChecked<FBoolProperty>(Fn->GetReturnProperty());
    auto* Player = CastFieldChecked<FObjectProperty>(*TFieldIterator<FProperty>(Fn));
    FStructOnScope Args(Fn);
    Player->SetObjectPropertyValue_InContainer(Args.GetStructMemory(), &Pawn);
    Actor.ProcessEvent(Fn, Args.GetStructMemory());
    return Result->GetPropertyValue_InContainer(Args.GetStructMemory());
}

TArray<FPawnTarget> DiscoverTargets(APawn& Pawn)
{
    TArray<FPawnTarget> Targets;
    TMap<FString, AActor*> Unique;
    for (TActorIterator<AActor> It(Pawn.GetWorld()); It; ++It)
    {
        const FString Id = Marker(**It);
        if (Id.IsEmpty() || *It == &Pawn)
            continue;
        if (Unique.Contains(Id))
            Unique[Id] = nullptr;
        else
            Unique.Add(Id, *It);
    }
    Unique.KeySort([](const FString& A, const FString& B) { return A < B; });
    for (const auto& Entry : Unique)
    {
        if (!Entry.Value)
            continue;
        const FString Id = Entry.Key;
        FPawnTarget Item{Id, Id, Entry.Value, 150.0,
            [Id](const APawn& Player, const AActor& Target)
            {
                return Marker(Target) == Id && InView(Player, Target);
            },
            [Id](APawn& Player, AActor& Target)
            {
                return TryInteract(Target, Player) ? FEvent{TEXT("interacted"), Id, {}, TEXT("pawn")}
                    : FEvent::Refuse(TEXT("interaction_denied"), Id, TEXT("pawn"));
            }};
        Item.bSupportsInteraction = Interaction(*Entry.Value) != nullptr;
        Item.Tracked = [Id](const APawn& Player, const AActor& Target)
        {
            return Marker(Target) == Id && InSight(Player, Target);
        };
        for (FName Tag : Entry.Value->Tags)
        {
            FString Value = Tag.ToString().ToLower();
            if (Value.RemoveFromStart(TEXT("playrelaykind:")) && ValidName(Value))
                Item.Kind = Value;
            else if (Value.RemoveFromStart(TEXT("playrelaylink:")) && ValidName(Value) && Value != Id)
                Item.Links.AddUnique(Value);
        }
        Targets.Add(MoveTemp(Item));
    }
    return Targets;
}
}
