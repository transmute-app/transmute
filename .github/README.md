<h1>
  <picture height=23px>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/transmute-app/transmute/refs/heads/main/assets/brand/beaker-white.svg" height=23px />
    <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/transmute-app/transmute/refs/heads/main/assets/brand/beaker-black.svg" height=23px />
    <img alt="Transmute logo, a small flask" src="https://raw.githubusercontent.com/transmute-app/transmute/refs/heads/main/assets/brand/beaker-white.svg" height=23px />
  </picture>
  Transmute
</h1>

[![License](https://img.shields.io/badge/license-MIT-green?logo=git&logoColor=white)](https://github.com/transmute-app/transmute/blob/main/LICENSE)
[![Docker](https://img.shields.io/badge/Docker-ready-2496ED?logo=docker&logoColor=white)](https://github.com/transmute-app/transmute/blob/main/docker-compose.yml)

![Docker Image Size](https://img.shields.io/docker/image-size/neonvariant/transmute?logo=docker&logoColor=white&color=gray&cacheSeconds=14400)
![GitHub repo size](https://img.shields.io/github/repo-size/transmute-app/transmute?logo=github&logoColor=white&color=gray&cacheSeconds=14400)

[![Run on PikaPods](https://www.pikapods.com/static/run-button.svg)](https://www.pikapods.com/pods?run=transmute)

**Transmute** is a free, open-source, self-hosted file conversion and compression tool built for privacy and automation. Convert images, video, audio, documents, spreadsheets, subtitles, and fonts entirely locally, or compress supported files to make them smaller without sending anything to a third party. Deploy in seconds with Docker, with no file size limits, no watermarks, and no external access to your files.

Full documentation on [our website](https://transmute.sh/docs/)!

## Screenshots
| Workspace | Uploaded Files | Previously Converted | Settings |
| --- | --- | --- | --- |
| <img src="https://raw.githubusercontent.com/transmute-app/transmute/refs/heads/main/assets/screenshots/workspace.png" width=100%> | <img src="https://raw.githubusercontent.com/transmute-app/transmute/refs/heads/main/assets/screenshots/files.png" width=100%> | <img src="https://raw.githubusercontent.com/transmute-app/transmute/refs/heads/main/assets/screenshots/jobs.png" width=100%> | <img src="https://raw.githubusercontent.com/transmute-app/transmute/refs/heads/main/assets/screenshots/settings.png" width=100%> |

Want to support us or follow along? Give us a star or jump in and contribute!

## Demo
Want to see a video demo? Check out our [YouTube](https://www.youtube.com/watch?v=wCa7I_UfpUs).

## Features

- **Privacy first**: Files are processed on your own server and never sent to third parties
- **OiDC / SSO support**: Login and account creation via OIDC providers such as Authentik, see the [docs](https://transmute.sh/docs/oidc/). Existing password users can link their provider under **My Account → Link SSO** before their first SSO sign-in. Use `/auth?local=1` to reach password sign-in when automatic SSO launch is enabled. Set `OIDC_ISSUER_URL` to the exact `issuer` in the provider’s discovery document, including any trailing slash.
- **Large files** can be uploaded without an application size limit. Processing depends on available memory and disk space.
- **100+ formats supported**: Images, video, audio, documents, spreadsheets, subtitles, and fonts
- **Built-in authentication**: User accounts, role-based access, and API key support out of the box
- **Docker ready**: Deploy with a single command, no complex setup required
- **REST API**: Automate and integrate file conversions via the built-in OpenAPI-documented API
- **Multiple themes**: Eight built-in themes with optional automatic light and dark mode switching

> [!WARNING]
> **Think carefully before exposing Transmute to the public internet / WAN.**
> Transmute includes built-in authentication and per-user data isolation, but is designed for trusted networks. If you expose it beyond your LAN, place it behind a reverse proxy with TLS and rate limiting. The maintainers are not responsible for security issues arising from your deployment configuration.

## Quickstart
```bash
wget "https://raw.githubusercontent.com/transmute-app/transmute/refs/heads/main/docker-compose.yml" && docker compose up -d
```
Then visit [localhost:3313](http://localhost:3313)

Full "Getting Started" guide: https://transmute.sh/docs/getting-started/

### Managing large jobs

**Jobs** groups files submitted together. Expand a batch to inspect individual jobs or download its completed files as a ZIP. Search by filename or filter by status to narrow the results. Turn off **Group by batch** to see individual jobs. Your browser remembers this choice.

On **Files** and **Jobs**, the table header selects the current page. Use **Select all** above the table to include matches on other pages. Selections survive paging and sorting. Changing the search or filter clears them. The action bar shows how many files or jobs each action affects.

Open **Jobs** and choose **Cancel** to stop a queued or running conversion or compression. If the server restarts, interrupted jobs appear as failed. Choose **Retry** to start one again while the original file is available. Jobs still waiting in the queue start normally.

Each queued job runs in a separate process. The processes share the container's memory limit. For large PDFs on a memory-constrained host, start with `CONVERSION_WORKER_CONCURRENCY=1` and `COMPRESSION_WORKER_CONCURRENCY=1`. Each queue defaults to five concurrent jobs. These settings control how many files run at once. A single file may still use one CPU core. For PDF/A conversion, `OCRMYPDF_JOBS` controls how many pages OCRmyPDF processes at once and defaults to one.

PDF-to-Word conversion processes 10 pages at a time by default and produces one editable DOCX. Set `PDF2DOCX_BATCH_SIZE` to a smaller positive number to reduce the memory needed for each batch. Smaller batches can take longer. For documents larger than one batch, allow temporary disk space for extracted images and the DOCX. Image-heavy files can require several times the size of the original PDF.

API clients can submit jobs to `POST /api/jobs` or `POST /api/compression-jobs` and cancel them with `POST /api/jobs/{id}/cancel` or `POST /api/compression-jobs/{id}/cancel`. The synchronous conversion and compression endpoints run inline.

## What Does Transmute Replace?
*For the record, I love all of these services and use them all frequently. Transmute is not up to par with any of them yet. But it will be!*
| Service | No Size Limits | Private | Free API |
| ------- | -------------- | ------- | -------- |
| [CloudConvert.com](https://cloudconvert.com/) | ❌ | ❌ | ❌ |
| [FreeConvert.com](https://www.freeconvert.com/) | ❌ | ❌ | ❌ |
| [Convertio.co](https://convertio.co/) | ❌ | ❌ | ❌ |
| [Vert.sh](https://vert.sh/) | ✅ | ✅ | ❌ |
| [ConvertX](https://github.com/C4illin/ConvertX) | ✅ | ✅ | ❌ |
| [Transmute](https://transmute.sh) | ✅ | ✅ | ✅ |

## Supported Formats

Transmute supports conversion across a wide range of file types, including images, video, audio, documents, structured data and spreadsheets, subtitles, fonts, and diagrams. The full list of supported formats and conversion pairs is maintained at [transmute.sh/conversions](https://transmute.sh/conversions)

Choose **SVG** to trace a PNG, JPEG, WebP, BMP, TIFF or GIF into editable vector paths. Logos and flat illustrations work best. Photos lose fine detail, and animated images or multipage files use only the first frame or page.

Choose **PDF** to print an XLSX, XLS, ODS, CSV or TSV file. LibreOffice Calc prints visible sheets in workbook order and fits wide tables across the page. Long tables continue on subsequent pages.

To turn a CSV or TSV file into a document table, choose **Markdown, DOCX, ODT, EPUB, RST or TeX**. The first row becomes the table header.

## Themes

In **Settings → Appearance**, turn on **Follow system appearance**, choose a theme for each mode, and select **Save Changes**. Both lists include built-in and custom themes. Transmute switches as soon as your device changes modes. Turning the switch off restores your manual theme.

| Dark Theme       | Screenshot | Light Theme      | Screenshot |
| ---------------- | ---------- | ---------------- | ---------- |
| Rubedo (Default) | <img src="https://raw.githubusercontent.com/transmute-app/transmute/refs/heads/main/assets/screenshots/rubedo.png" width=100%> | Albedo           | <img src="https://raw.githubusercontent.com/transmute-app/transmute/refs/heads/main/assets/screenshots/albedo.png" width=100%> |
| Citrinitas       | <img src="https://raw.githubusercontent.com/transmute-app/transmute/refs/heads/main/assets/screenshots/citrinitas.png" width=100%> | Aurora           | <img src="https://raw.githubusercontent.com/transmute-app/transmute/refs/heads/main/assets/screenshots/aurora.png" width=100%> |
| Viriditas        | <img src="https://raw.githubusercontent.com/transmute-app/transmute/refs/heads/main/assets/screenshots/viriditas.png" width=100%> | Caelum           | <img src="https://raw.githubusercontent.com/transmute-app/transmute/refs/heads/main/assets/screenshots/caelum.png" width=100%> |
| Nigredo          | <img src="https://raw.githubusercontent.com/transmute-app/transmute/refs/heads/main/assets/screenshots/nigredo.png" width=100%> | Argentum | <img src="https://raw.githubusercontent.com/transmute-app/transmute/refs/heads/main/assets/screenshots/argentum.png" width=100%> |

## API Documentation
When the app is running the API docs are available at http://TRANSMUTE_IP:3313/api/docs

## Contributing

Transmute is human-led and maintainer-reviewed. See the [contributing guide](https://github.com/transmute-app/transmute?tab=contributing-ov-file) for how to get involved.

### Our Awesome Contributors

<a href="https://github.com/transmute-app/transmute/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=transmute-app/transmute" alt="Image with all contributors"/>
</a>

## Star History

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/image?repos=transmute-app/transmute&type=Date&theme=dark" />
  <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/image?repos=transmute-app/transmute&type=Date" />
  <img alt="Star History Chart" src="https://api.star-history.com/image?repos=transmute-app/transmute&type=Date" />
</picture>
