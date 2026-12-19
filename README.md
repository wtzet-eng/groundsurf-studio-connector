# GroundSurf Studio Connector 0.11.0 for QGIS

Start with a place in QGIS. Ask a question, review the available evidence and carry one investigation into Studio or Thermal. Connector also supports local wells, geological contacts, preliminary modelling and visualisation.

**Experimental release for QGIS 3.34–3.x.** The QGIS plugin is self-contained. You can use manual discovery without the standalone GroundSurf Connector application, a model download, an AI account or an API key.

## Install or upgrade

1. Back up your QGIS project, GeoPackages and investigations. In QGIS, use **Settings → User Profiles → New Profile** to try the plugin separately. If the older separate GroundSurf Connect plugin is installed, disable it first. Both use the same Processing identifier.
2. Get the plugin asset **GroundSurf-Studio-Connector-0.11.0.zip** from the [release page](https://github.com/wtzet-eng/groundsurf-studio-connector/releases/tag/v0.11.0). Leave it zipped. The source archives on GitHub are for developers.
3. Check its SHA-256 against the release checksum. On Windows PowerShell use `Get-FileHash .\\GroundSurf-Studio-Connector-0.11.0.zip -Algorithm SHA256`. On Linux use `sha256sum GroundSurf-Studio-Connector-0.11.0.zip`.
4. In QGIS choose **Plugins → Manage and Install Plugins → Install from ZIP**. Choose the file and review the prompt. Enable **GroundSurf Studio Connector** under **Installed**.
5. **Restart QGIS after upgrading.** On QGIS 3.34.4 an already active 0.10.1 installation can be replaced successfully and stay inactive until QGIS restarts. Confirm 0.11.0 under **Installed** and open the dock. The plugin identifier remains `groundsurf_geothermal`. The QGIS catalogue may display the historical title GroundSurf Geothermal.

To remove the plugin, save your work, untick it under **Installed**, then choose **Uninstall Plugin** and restart QGIS. In a Windows-build test under Wine, QGIS removed all plugin files but reported a folder cleanup error. Unticking it first prevents a residual enable flag. Avoid deleting your profile or projects. To return to an earlier preview, reinstall its original ZIP and restart QGIS. Work on copies of earlier projects. Keep any referenced files alongside the investigation.

## Start with a question

Choose **Basic review**. For example, try “How could groundwater affect a steep slope near Bonn?” The review shows the evidence inventory, a location to confirm, what needs checking and an appropriate application. It runs locally. No files are acquired, no calculations are run and the study area stays unchanged. Confirm the location and review dates, measurements, units and limitations yourself. **Continue** opens the established QGIS workflow.

**Local AI** and **Cloud AI** are optional. After a Basic review of a mixed or unclear question, choose **Ask AI** for a second opinion. Review the model, destination and question before agreeing. Only the question goes to this topic classifier. Its reply can suggest topics but cannot execute anything. For a known single topic the plugin stays with the offline review. Other optional AI features have separate sharing prompts. Qwen3 4B remains the recommended local model. Larger models were slower and gave no consistent advantage in a small development benchmark.

## Exchange reviewed results with a specialist application

Choose **Investigation evidence → Retain an evidence table** for a UTF-8 CSV with a header. State the source, date, coordinate system, vertical reference, units and limitations. Classify it as an observation, interpretation, assumption, simulation or synthetic example. The file is preserved as supplied. The plugin checks structure only. Use a new table name for an independent source. Reusing the name with changed bytes creates a revision.

1. Select the study area and describe the question. Use **Basic review** or choose the workflow manually. Review the sources before acquiring data.
2. Open **Investigation evidence → Continue in a specialist application**. Choose the companion version, record assumptions and select the relevant current objects. The saved investigation area is used if present. Records with missing or outdated links need review first.
3. Inspect the exact JSON request. Only the question, identifiers, capability and input references leave this step. Source files, data tables, numerical inputs and assumptions need separate review in the specialist application. Choose a new filename. Save the **full investigation** before switching applications. A selected-only Studio transfer omits the scientific inventory.
4. In the corresponding development copy select **Connector**, open the request and verify the calculation or survey yourself. Return the native report. The installed public application may lack this development control.
5. In QGIS choose **Receive scientific file**. Review the summary, association and dependency references before accepting. Open **Scientific objects** to inspect the result or save the original report. Save the updated investigation. A changed input can mark dependants for recalculation. For an interrupted exchange, recover the working investigation and export the pending request again from **Scientific objects**.

| Application | Verified interface | Scientific limits |
|---|---|---|
| Site Intelligence | Manifest 1.2.0 import and reviewed German point | An unknown observation stays unknown. |
| Studio | Version 2 investigations, borehole intervals, interpreted section line and bounded model geometry | Reading a report into the inventory does not make it an editable native surface. |
| Hydro 0.1.92 development copy | Modelled head range by layer and time with datum, provenance and source hashes | The full grid, numerical model and boundary conditions stay in Hydro. |
| Thermal | Reviewed location, Studio thermal profiles and calculation records | Recheck all assumptions. Groundwater protection is separate from thermal response. |
| Slope Stability S0.5.6 development copy | Trial surface, section, assumed pressure conditions and method comparison | Local coordinates. No design or slope safety judgement. |
| GPR 1.0.0-beta.2 development copy | Local line geometry, reviewed timing, diffraction picks, trial velocity and SEG-Y hash | No automatic depth, global CRS or geological horizon assignment. |
| Seismic 2.9.2-public-preview.1 development copy | Survey inventory and quality checks | No new migration, interpreted structure or depth conversion. |
| Terminal | Passive MODFLOW 6 steady51 benchmark receipt | No solver launch, tool registration or site certification. Receipt paths can contain private information. |

The four specialist controls were verified in separate development builds. This ZIP includes only the QGIS plugin. No executable, model, companion installer, private case or network service is bundled. If a control is absent, use your existing application, retain the original outputs and attach a documented evidence table where appropriate.

### File protocol

The plugin keeps the original investigation UUID and scientific manifest. It uses the shared GroundSurf Connector C2.1 file contracts. Requests use `groundsurf.exchange.v2`, kind `operation`, with explicit human approval required and execution disabled. A return must use `groundsurf.specialist.review.v1`, carry the same investigation, operation, application, capability and ordered inputs, and match the request and native document digests. A report can be accepted only once. The request refers to the current assumptions and selected scientific objects by hash. Names alone cannot establish identity.

Files are reviewed locally. There is no background polling, arbitrary command dispatch or direct application connection. A digest verifies bytes. It cannot authenticate an author or prove which inputs were actually used. Retain the native model, source survey, decisions and project alongside the investigation. The review only tracks changes recorded in the investigation. Re-import a revised source before relying on its status.

## Try a local investigation

Choose an area on the map. Ask to inspect the available layers or choose the data yourself. Review sources, licences, spatial coverage, coordinate systems, dates and units. Import your own well logs and contacts for modelling. A borehole location alone supplies no stratigraphy. Save the investigation before closing the project. Reopen it to review source identities and dependencies. Recheck results marked missing or outdated.

### Review a ground-source heat pump question

Enter “I would like to explore whether this site is suitable for a ground-source heat pump.” Select the exact site. The guided pilot accepts a reviewed German map point or a supported Site Intelligence evidence manifest (1.2.0) with a German point. The point must agree with the saved investigation area. For other regions, use the manual tools.

The pilot displays what is known, what remains uncertain and the next available actions. In Brandenburg you can separately approve a bounded query to the official groundwater protection service. Check the returned point and evidence before accepting. Keep the saved investigation and export the location file. In Thermal use **Closed-loop → Open site or reviewed evidence** and review the file. A previously retained, current location can be exported again without a new query. Studio can read supported investigation files for geological work.

A point intersection describes the returned map evidence only. A missing polygon leaves coverage uncertain. The workflow gives no drilling permission, regulatory determination, engineering design or geothermal suitability decision. Validate the original data and check current restrictions with the responsible authority. The navigation catalogue does not start a simulation.

## Optional services and privacy

- The guided heat-pump review runs locally. Online evidence requests can send a selected point or area to data providers. Review destinations before sharing. A selected file may include coordinates, original records and identifying details.
- Manual operation remains available. Optional local AI uses a separately configured Ollama or llama.cpp service. Optional OpenAI, Mistral, Gemini and xAI requests require your own credentials and may cost money. A ChatGPT subscription does not enable API access through this plugin. Account sign-in is disabled in this build.
- The plugin runs inside QGIS and uses its Python, GDAL and coordinate transformation libraries. Companion applications, optional calculation engines, local models and external visualisation tools are separate. Do not follow instructions embedded in imported material. Check every suggested action.
- Keep original scientific files and interpretation notes. Matching checksums do not certify scientific validity. Share only information you have permission to disclose.

## Source and feedback

The plugin source is in `groundsurf_geothermal`. The release builder is `tools/build_zip.py`. Use a clean checkout and Python 3.12. To report a reproducible issue, include the plugin version, QGIS version, operating system and a synthetic example in the [issue tracker](https://github.com/wtzet-eng/groundsurf-studio-connector/issues). Remove private evidence, credentials and local paths.

Distributed under GPL-3.0-or-later with the original licence notices retained.

## Verification on 19 December 2026

The extracted release ZIP passed 325 regression executions and twelve interface checks on Ubuntu with QGIS 3.34.4. Four real specialist reports were also reviewed through the QGIS receiving dialog, saved, reopened and checked in Studio. The synthetic groundwater example ran Hydro with MODFLOW 6.8.2. Separate tests exercised the Thermal solver, pressure assumptions on a trial slope, GPR diffraction fitting and seismic survey quality control. The Terminal example used a retained benchmark. No live cloud model was required.

The Windows QGIS 3.44.17 binaries were tested locally under Wine 11 on Ubuntu, including install, upgrade, restart, disable-first removal, 29 targeted tests and twelve interface checks. Native Windows 10 and 11, QGIS 4, every intermediate QGIS 3.x build, live cloud providers and the legal status of any site have not been qualified.

Bandit reported no findings. The six detect-secrets matches were verified shared registry references and checksums. No alert remained unresolved.
