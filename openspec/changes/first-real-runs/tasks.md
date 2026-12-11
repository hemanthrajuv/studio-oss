# Tasks

## 1. First eval baselines (from evals-and-arena 2.4)

- [ ] 1.1 Precondition, the owner's call: the dev box GPU works after the owner reboots it to clear the NVIDIA driver/library mismatch, and local ComfyUI renders a still. Verify that `nvidia-smi` succeeds and a ComfyUI test still is written
- [ ] 1.2 Record the first baselines and recordings for the starter eval sets: text prompts judged by the `claude_cli` adapter, generation sets on local ComfyUI, within a quote the owner approves. Verify that `make test` runs the offline evals green with no credentials and that the report lists every shipped set
- [x] 1.3 Before 1.2's recordings: the offline harness tells the judge what each picture case asked for: the request the picture was made from and the case's variables, such as count, colour and position, instead of only "case N" (from st-lsweb's note). Verify the pytest on mocks: the judge's prompt for a picture case holds its count and colour text, and existing recordings still replay

## 2. First benchmark run (from open-source-release 8.4)

- [ ] 2.1 Add a library prompt for object scenes (GenEval items fill only `subject`) and its eval set, through the library tool, promoted on an eval win. Verify that the paired runner accepts GenEval items for it on `bench/fixtures/tiny` with the mock provider
- [ ] 2.2 First real GenEval run on one local model, after an explicit yes to the estimate; ArcFace is not run, since its weights are non-commercial. Verify that the results folder and docs page are committed with raw numbers and method

## 3. Release (from open-source-release 9.1 and 9.2; the owner's final go)

- [ ] 3.1 After the owner's go: the release workflow builds and pushes the images and the chart, generates notices, and adds the `UPGRADING.md` section. Verify that a release-candidate tag produces the images, chart and notices, and that the compose and kind smoke tests pass against them
- [ ] 3.2 After the owner's final go: run the export, review the scan report, and create the public repository from it. Verify that the public repo's single commit passes the header, DCO, licence and scan checks
