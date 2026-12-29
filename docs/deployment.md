# Wdrożenie na Azure

Całe środowisko opisuje [`infra/main.bicep`](../infra/main.bicep), więc można je
usunąć i odtworzyć jednym skryptem.

```mermaid
flowchart LR
    Player[Przeglądarka] -->|HTTPS i WSS, 443| LB[Load balancer i ingress Container Apps]
    Player -.->|HTTP, 80: przekierowanie| LB
    subgraph VNet[Sieć prywatna 10.20.0.0/16]
        LB --> App[Aplikacja: jedna instancja]
        Jobs[Zadania: role bazy i migracje] -->|TLS, verify-full| DB[(PostgreSQL bez publicznego IP)]
        App -->|TLS, verify-full| DB
    end
    App --> Logs[Log Analytics]
    GitHub[GitHub Actions] -->|OIDC, bez hasła| App
    GitHub --> Jobs
```

## Decyzje bezpieczeństwa

- **Baza** działa w prywatnej podsieci. Reguła sieciowa wpuszcza tylko podsieć
  aplikacji na port 5432.
- **TLS do bazy** używa `sslmode=verify-full`, więc aplikacja sprawdza certyfikat i
  nazwę serwera.
- **Trzy konta bazy:** administrator tworzy role, `ruletka_owner` wykonuje migracje,
  a aplikacja używa `ruletka_app`, które tylko czyta i zapisuje dane.
- **Hasła** losuje skrypt i trafiają wyłącznie do sekretów Azure. Każde uruchomienie
  skryptu wymienia je na nowe.
- **GitHub** loguje się do Azure przez OIDC, tylko z gałęzi `main`. Może zmienić
  aplikację i zadanie migracji, ale nie ma dostępu do hasła administratora bazy.
- **Prawdziwe IP klienta:** nagłówek `X-Forwarded-For` jest brany pod uwagę tylko od
  load balancera, a wartości dopisane przez klienta są ignorowane.
- **Jedna instancja** aplikacji, bo zegar rund działa w jej procesie. Podczas
  wdrożenia stara i nowa wersja mogą przez chwilę działać równolegle.

## Pierwsze uruchomienie

1. Po merge'u do `main` workflow `Deploy` buduje obraz `ghcr.io/regulewicz/bsiaw`.
   Ustaw ten pakiet na GitHubie jako publiczny.
2. W Azure Cloud Shell (Bash) sklonuj repozytorium i uruchom:

   ```sh
   ./infra/deploy.sh ghcr.io/regulewicz/bsiaw:<commit> polandcentral
   ```

   Region musi być dozwolony w subskrypcji (Azure Policy, „Allowed locations”).
   Jeśli Azure zgłosi `RegionalAllocationFailed`, w regionie brakuje maszyn tego
   rozmiaru. Podaj większy, np. `DB_SKU=Standard_B2s ./infra/deploy.sh …`, i używaj
   go przy każdym kolejnym uruchomieniu.
3. W ustawieniach repozytorium dodaj sekrety `AZURE_CLIENT_ID` (z wyniku skryptu),
   `AZURE_TENANT_ID` i `AZURE_SUBSCRIPTION_ID` oraz zmienną `AZURE_DEPLOY=true`.
   Od tej chwili każdy merge do `main` wdraża się sam.

## Własna domena

W DNS dodaj rekord CNAME `www` wskazujący na adres aplikacji oraz TXT `asuid.www` z
kodem weryfikacyjnym. Potem:

```sh
az containerapp hostname add -g spinmee-rg -n spinmee-app --hostname www.example.tech
az containerapp hostname bind -g spinmee-rg -n spinmee-app --hostname www.example.tech \
  --environment spinmee-env --validation-method CNAME
```

Przy kolejnym uruchomieniu `deploy.sh` podaj `CUSTOM_DOMAIN` i `CERTIFICATE_NAME`,
inaczej skrypt odłączy domenę.

## Usunięcie środowiska

Usuwa także bazę ze wszystkimi danymi:

```sh
az group delete --name spinmee-rg
```
