# TopoRender 4.0

Motor ortográfico de relevo sombreado de altíssima velocidade e qualidade **estilo Blender Cycles** (sem ruído Monte Carlo), escrito em **Python + Numba LLVM** com Studio Web local minimalista.

## Início rápido com Docker

### Windows — configurar o Docker pela primeira vez

Se o Docker Desktop já estiver rodando com contêineres Linux, pule para
[Iniciar o Studio](#iniciar-o-studio).

1. Confira os [requisitos do Docker Desktop para Windows](https://docs.docker.com/desktop/setup/install/windows-install/),
   incluindo a virtualização habilitada na BIOS/UEFI.
2. Abra o **PowerShell como administrador**. Se ainda não tiver o
   [WSL](https://learn.microsoft.com/pt-br/windows/wsl/install), execute
   `wsl --install` e reinicie o computador. Depois, execute `wsl --update`.
3. Baixe e instale o [Docker Desktop para Windows](https://docs.docker.com/desktop/setup/install/windows-install/).
   Abra o aplicativo e aguarde a inicialização. Em **Settings > General**, se a
   opção **Use the WSL 2 based engine** estiver disponível, deixe-a marcada e
   aplique as alterações. Consulte o [guia do Docker com WSL 2](https://docs.docker.com/desktop/features/wsl/).
4. Em uma nova janela do PowerShell, sem privilégios de administrador, verifique o ambiente:

   ```powershell
   docker info --format '{{.OSType}}'
   docker compose version
   ```

   O primeiro comando deve retornar `linux` e o segundo, a versão do Compose.
   Se aparecer `windows`, abra o menu do Docker Desktop na bandeja do sistema,
   selecione **Switch to Linux containers** e repita a verificação.
5. No Explorador de Arquivos, abra a pasta que contém `compose.yaml`, digite
   `powershell` na barra de endereço e pressione **Enter**. Execute o comando abaixo nessa janela.

### Iniciar o Studio

Com o Docker em execução, dê dois cliques em `iniciar.bat` no Windows ou rode
`./iniciar.sh` no Linux. Os scripts aguardam o Studio responder antes de abrir
o navegador. No Linux sem ambiente gráfico, use o endereço exibido no terminal.

Para iniciar manualmente com uma versão do Docker Compose que suporte `--wait`,
rode na raiz do projeto:

```bash
docker compose up -d --build --wait
```

Quando o comando terminar com sucesso, abra **[TopoRender Studio](http://127.0.0.1:8765)**.
O acesso fica restrito ao computador local. Não é preciso instalar Python no host.

Na primeira execução, o Docker baixa a imagem e as dependências. O Studio prepara
os kernels do Numba antes de aceitar conexões. A opção `--wait` aguarda a resposta
da API. Depois de atualizar o código, repita o mesmo comando.

| Tarefa | Comando |
| --- | --- |
| Conferir o estado do Studio | `docker compose ps` |
| Acompanhar a inicialização | `docker compose logs -f studio` |
| Parar e manter os dados | `docker compose down` |
| Iniciar novamente | `docker compose up -d --wait` |
| Rodar os testes da interface | `docker compose run --rm web-tests` |
| Rodar os testes Python com cobertura | `docker compose run --rm --build tests` |

O volume `data` mantém uploads, imagens exportadas, tiles e cache do Numba em
`/home/studio/.toporender`. Para copiar as exportações para o computador, execute
`docker compose cp studio:/home/studio/.toporender/outputs ./exportacoes` após renderizar.
**Evite `docker compose down -v`**, pois remove o volume e os arquivos salvos.

Se a porta 8765 estiver ocupada, altere o mapeamento em `compose.yaml` para
`127.0.0.1:8766:8765`, repita o comando de inicialização e abra
[http://127.0.0.1:8766](http://127.0.0.1:8766). Se o serviço continuar em
`starting`, consulte os logs para acompanhar o aquecimento.

### Ajustar o consumo de recursos

Para personalizar os valores, copie `.env.example` para `.env` na raiz do projeto.
No PowerShell, use `Copy-Item .env.example .env`. No Linux, use `cp .env.example .env`.
Se já tiver um `.env`, acrescente apenas as variáveis desejadas. Altere
`TOPORENDER_PROFILE` e repita a inicialização.

| Perfil | Threads Numba | Orçamento de RAM | Cache de renderização |
| --- | ---: | ---: | ---: |
| `basic` | 2 | 2048 MiB | 256 MiB |
| `standard` (padrão) | 4 | 4096 MiB | 512 MiB |
| `advanced` | 8 | 16384 MiB | 2048 MiB |

Para sobrescrever o perfil, use `TOPORENDER_THREADS`, `TOPORENDER_RAM_MB` e
`TOPORENDER_CACHE_MB`. As threads são limitadas às CPUs disponíveis. O cache
em memória pode ser desativado com zero. O orçamento é uma estimativa do
Studio, sem reserva de RAM ou alteração dos limites do Docker. Ajuste-o à
memória disponível. Para 8K, use o perfil avançado em uma máquina com RAM suficiente.

### Preview, exportação e arquivos

- Ao ajustar a cena, o Studio solicita 384 px e refina a imagem após pausas de
  300 ms e 1 s, respeitando a resolução selecionada. O tempo efetivo depende do motor.
- Exportações têm prioridade sobre previews na fila. **Cancelar** interrompe
  o trabalho na próxima troca de etapa. A estimativa de tempo é aproximada.
- Em **Armazenamento**, consulte o espaço ocupado e limpe apenas os tiles.
  Uploads, exportações e o cache do Numba permanecem no volume.
### Arquivos suportados

#### Importação no Studio

| Uso | Formato | Extensões |
| --- | --- | --- |
| Terreno (modelo digital de elevação ou DEM) | GeoTIFF, TIFF ou PNG com valores de elevação | `.tif`, `.tiff`, `.png` |
| Imagem de sobreposição | PNG, JPEG, WebP, TIFF ou GeoTIFF | `.png`, `.jpg`, `.jpeg`, `.webp`, `.tif`, `.tiff` |
| Vetores | GeoJSON com sistema de referência de coordenadas (CRS) declarado em `crs.properties.name` | `.geojson`, `.json` |
| Vetores | Shapefile com componentes selecionados juntos ou compactados | `.shp` + `.shx` + `.dbf` ou `.zip` |
| Vetores | KML ou KMZ com um único documento KML | `.kml`, `.kmz` |
| Vetores | Uma ou mais camadas vetoriais de um GeoPackage | `.gpkg` |
| Projeto | Cena do TopoRender, versões 1, 2 ou 3 | `.toporender` |

- **Imagens** têm limite de 512 MiB e 64 milhões de pixels por arquivo.
  Na API, use o caminho retornado por `/api/upload` para o DEM ou a sobreposição.

Use **Abrir** para carregar um projeto ou importar os arquivos da tabela.
Para TIFF, GeoTIFF ou PNG, escolha entre terreno e sobreposição. A seleção
de vários arquivos serve apenas para os componentes de um mesmo Shapefile.

#### Como importar vetores

Use **Abrir** ou **Camadas → Importar vetor**. Cada importação adiciona
camadas no topo da lista. Quando um arquivo combina pontos e polígonos,
o Studio separa os dois tipos para que você possa editá-los independentemente.

- A caixa ao lado do nome mostra ou oculta uma camada. Clique no nome
  para editar cor, opacidade e raio dos pontos ou espessura dos contornos.
- Use as setas para mudar a ordem. A primeira camada aparece sobre as outras.
  **Remover** retira a camada da cena e preserva o arquivo original.
- Marque **Recortar terreno** em uma camada de polígonos. Só uma camada
  recorta o terreno por vez. Ocultar seu contorno mantém o recorte ativo.
- **Vetorial 2D** abre automaticamente sem um terreno georreferenciado.
  O Leaflet incluído no Studio enquadra os vetores em fundo neutro e funciona
  sem internet. Use **Zoom para camada** ou **Enquadrar camadas** para navegar.
  Cada projeto aceita até 64 camadas. O PNG 2D inclui os vetores visíveis na
  área exibida e exclui o mapa-base.
- **Mapa** adiciona o fundo do [OpenStreetMap](https://www.openstreetmap.org/copyright).
  A consulta online revela ao provedor a região e o zoom dos blocos solicitados.
  Os arquivos e atributos permanecem locais. Se a conexão falhar, o Studio
  volta ao fundo neutro.
- **Relevo** exige um DEM com CRS e transformação válidos que cubra a área.
  Importe um GeoTIFF georreferenciado ou use **Gerar relevo desta área**
  para preparar uma consulta online ao Terrarium.

- **Shapefile** — Selecione juntos `area.shp`, `area.shx` e `area.dbf` ou
  coloque esses arquivos na raiz de um ZIP. Inclua `area.prj` para coordenadas
  projetadas. Sem ele, o Studio assume WGS 84 se os limites forem geográficos.
  O arquivo `area.cpg` é opcional. Um `.shp` sozinho é insuficiente.
- **KML e KMZ** — Use pontos e polígonos em WGS 84. Uma `MultiGeometry`
  pode reunir vários pontos ou vários polígonos do mesmo tipo. O Studio lê
  longitude e latitude e ignora altitude, estilos e imagens auxiliares.
  Links de rede e DTD são rejeitados. O XML tem limite de 16 MiB, 250.000
  elementos e 64 níveis de profundidade. O KMZ aceita até 256 entradas.
- **GeoPackage** — Na janela de importação, marque as camadas desejadas.
  Camadas vazias aparecem desabilitadas. O Studio aceita até 256 camadas vetoriais em tabelas
  comuns com CRS definido. Camadas raster, vistas SQL e geometrias estendidas
  ficam fora do suporte. Atributos binários são ignorados.

O Studio aceita pontos, multipontos, polígonos e multipolígonos válidos.
Linhas não são aceitas. Os vetores são reprojetados para WGS 84 e podem ser
usados para exibir contornos ou recortar o terreno com polígonos.

Cada envio aceita até 50.000 feições e 100 MiB. O limite de 100 MiB também
vale para o conteúdo descompactado e para o GeoJSON gerado. KML, KMZ e
GeoPackage têm limite de 2 milhões de coordenadas por importação.

#### Exportação e salvamento no Studio

| Saída | Extensão | Quando usar |
| --- | --- | --- |
| PNG de 8 ou 16 bits | `.png` | Para qualquer cena, inclusive sem referência espacial. |
| GeoTIFF | `.tif` | Para preservar o georreferenciamento e a máscara de dados ausentes (NoData). Exige DEM com CRS e transformação espacial válidos. |
| Projeto TopoRender | `.toporender` | Para retomar a edição. A versão 3 preserva as camadas, os estilos e o recorte. Projetos sem camadas continuam na versão 2. |

Na [linha de comando](#2-renderizar-via-cli), `render` lê uma cena em JSON
(`.json`) com caminhos locais e grava PNG. Use a extensão `.png` na saída.

### Projetos, recuperação e edição

- **Salvar** cria um arquivo portátil `.toporender` e baixa uma cópia para o
  computador. O arquivo inclui os parâmetros da cena, DEM, sobreposição, opções
  de exportação, enquadramento do preview e miniatura. Os recursos importados
  precisam estar disponíveis no Studio; cada upload aceita até 512 MiB. O
  projeto completo pode ter até 1 GiB.
- **Abrir** importa um arquivo `.toporender` sem substituir o arquivo original.
  O Studio também guarda uma cópia no volume Docker e exibe projetos recentes,
  com miniaturas, no painel **Projetos > Recentes**. Essa lista fica
  disponível após reiniciar o contêiner.
- As alterações são salvas no armazenamento local do navegador. Ao reabrir o
  Studio, use **Recuperar** para restaurar a sessão ou **Descartar** para
  removê-la. A recuperação verifica se os arquivos usados pela sessão continuam
  disponíveis.
- Use **Desfazer** e **Refazer**, ou `Ctrl+Z` e `Ctrl+Y`, para percorrer até
  100 estados da cena. Os atalhos não interceptam a digitação em campos de texto.
- Os painéis **Ferramentas** e **Inspetor** podem ser recolhidos. Arraste as
  divisórias para ajustar suas larguras ou foque uma delas e use as setas do
  teclado. **Tela cheia** amplia o editor. A barra inferior mostra CPU, RAM,
  dimensões do preview, zoom, tempo e progresso.
- Use **Exportar PNG** para escolher resolução e profundidade de cor. Para ver o terreno inteiro, clique em **Ajustar** na barra inferior.
- Selecione uma ferramenta à esquerda para abrir sua seção à direita. Pesquise os ajustes no Inspetor e marque presets ou paletas com a estrela.
  Em **Fixar antes**, capture a imagem atual e mova o divisor para comparar a
  próxima versão; a imagem de referência permanece independente dos novos
  previews e acompanha o zoom e o deslocamento.

### Mapas e cartografia

- O seletor de área usa tiles de elevação **AWS Terrarium**. Arraste no mapa ou
  edite longitude e latitude para estimar zoom, quantidade de tiles e espaço em
  cache antes de baixar. Áreas acima de 1024 tiles são bloqueadas. Tiles já
  baixados ficam no volume Docker e podem ser reutilizados. Se a fonte estiver
  indisponível, a cena atual é preservada.
- No Inspetor, configure curvas de nível em metros, escala gráfica, seta do
  norte verdadeiro, grade de coordenadas e rótulos. Esses elementos acompanham
  o terreno no preview PNG e na imagem RGB do GeoTIFF, sem alterar sua máscara.
- A paleta **Personalizada** usa de 2 a 32 paradas, cada uma com altitude em
  metros e cor hexadecimal sRGB. Os valores devem ficar dentro da faixa válida
  do terreno renderizado e são salvos no projeto.
- O cálculo solar usa os controles nativos de data e hora do navegador, um fuso
  IANA e coordenadas geográficas. Para um DEM georreferenciado, o Studio sugere
  o centro do terreno; sem CRS, informe latitude e longitude. Horários locais
  repetidos pelo horário de verão usam a primeira ocorrência, e horários
  inexistentes ou fusos inválidos são rejeitados. A posição segue o algoritmo
  aproximado de [NOAA](https://www.gml.noaa.gov/grad/solcalc/solareqns.PDF). Se
  o Sol estiver abaixo do horizonte, a luz direta e suas sombras são desligadas,
  mantendo a iluminação do céu. Desativar o cálculo restaura os ajustes manuais.
  As dependências de runtime em `requirements.txt` e `pyproject.toml` incluem
  `tzdata` para disponibilizar os fusos IANA usados pelo Python no Windows.

### Medir desempenho

```bash
docker compose run --rm --no-deps studio python -m toporender bench --size 384 --quality fast --json
```

Repita com a mesma cena, resolução, qualidade e perfil. Compare as etapas
em milissegundos e os acertos de cache. O campo `peak_mib` mede o maior RSS
do processo até cada etapa no Linux. A medição sem cache ocorre após o
aquecimento do Numba. O arquivo de exportação do benchmark é temporário.

<img width="3441" height="4090" alt="toporender_golden_sunset_4096px_1796428693 (1)" src="https://github.com/user-attachments/assets/1781e78b-b430-4ab1-8e9a-1adafa9d933f" />

## Principais Recursos

- **Relevo Ultra Nítido (100% Detalhe do DEM):** preserva a resolução nativa de arquivos GeoTIFF/PNG e tiles AWS Terrarium (sem borramento destrutivo), com normais **Horn 3×3** idênticas à malha suave do Blender e realce opcional de micro-relevo.
- **Iluminação Física Rápida em Numba LLVM:**
  - **Sombras suaves exatas $O(N)$** via envoltória convexa monotônica por linhas de luz sub-pixel (controle total: ligar/desligar, intensidade, penumbra angular, blur extra e clareamento de sombras).
  - **GTAO analítico (Jimenez)** + **Micro-AO de fendas** em resolução nativa.
  - **Radiosidade direcional multi-bounce (GI)** amostrando luz solar refletida nas encostas opostas.
  - **BRDF Oren-Nayar** para vista ortográfica + **AgX Filmic (Blender 4)** e **ACES Filmic**.
- **Chão, Enquadramento & Mar Realista PBR:**
  - Reparo automático de buracos internos `nodata` e recorte automático de bordas vazias do DEM.
  - Enquadramento em `Livre`, `16:9`, `1:1`, `4:5`, `3:2`, `9:16` + expansão livre do chão/mar (`0%–120%`) e nível do mar configurável.
  - 3 modos de base: **Chão Sólido** (cor livre), **Mar Realista PBR** (6 oitavas de ondas, reflexo Fresnel, brilho solar GGX, batimetria costeira e espuma) e **Transparente** (PNG RGBA).
- **Nuvens Volumétricas 2.5D:** 5 tipos físicos (`Cúmulos`, `Orográfica`, `Névoa de vale`, `Estratos`, `Cirros`), raymarch Beer–Powder, sombra 3D projetada pela altitude, seletor de região (`Ambos`, `Só Relevo`, `Só Chão/Mar`) e pincel interativo.
- **Mapa / Imagem Overlay:** aplique mapas geológicos, vintage ou ortofotos sobre o relevo com iluminação e sombras físicas.
- **Exportação Lossless até 8K (8192 px, 8/16-bit PNG)** com DPI embutido e viewport interativo com zoom até 1000%.

## Instalação local sem Docker (Python 3.10+)

```bash
pip install -r requirements.txt
# ou como pacote editável:
pip install -e ".[dev]"
```

## Uso local sem Docker

### 1. Abrir o Studio Web local
```bash
python -m toporender studio
```
Acesse **http://127.0.0.1:8765** (no Windows, você também pode dar dois cliques em `iniciar_studio.bat`).

### 2. Renderizar via CLI
```bash
python -m toporender render cena.json -o relevo_4k.png
```

### 3. Benchmark de performance
```bash
python -m toporender bench --size 1024 --quality high
```

### 4. Rodar testes com as dependências de desenvolvimento
```bash
pytest -v
```

## Estrutura do Projeto

```text
toporender/
  __init__.py   # Versão e configuração do cache Numba
  __main__.py   # Ponto de entrada `python -m toporender`
  config.py     # Configuração e validação por seção
  catalog.py    # Presets, paletas e locais
  memory.py     # Orçamento de RAM e cache compartilhado
  jobs.py       # Fila e cancelamento
  storage.py    # Uploads, validação e uso de disco
  benchmark.py  # Cenários de desempenho
  dem.py        # Loader GeoTIFF/PNG/Terrarium, reparo nodata e enquadramento
  lighting.py   # Kernels Numba O(N): normais, sombras suaves, GTAO e bounce GI
  shade.py      # Shader PBR (terreno + mar PBR), AgX/ACES e export PNG 8/16-bit
  clouds.py     # Motor volumétrico 2.5D de nuvens e sombra 3D
  pipeline.py   # Orquestrador com cache LRU compartilhado entre estágios
  server.py     # Servidor HTTP local (stdlib, zero dependências extras)
  cli.py        # CLI: studio, render, bench
  web/          # Interface, projetos, histórico, busca, comparação e viewport
  projects.py   # Arquivos .toporender, validação e projetos recentes
tests/
  test_projects.py
  test_studio.py
  test_toporender.py
```

## Licença

Distribuído sob a licença **MIT**. Veja [LICENSE](LICENSE).
