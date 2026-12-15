import SwiftUI
import UniformTypeIdentifiers
import UIKit

struct ArchiveDocument: FileDocument {
    static var readableContentTypes: [UTType] { [.json] }

    var data: Data

    init(data: Data) { self.data = data }

    init(configuration: ReadConfiguration) throws {
        data = configuration.file.regularFileContents ?? Data()
    }

    func fileWrapper(configuration: WriteConfiguration) throws -> FileWrapper {
        FileWrapper(regularFileWithContents: data)
    }
}

struct DataView: View {
    @Environment(BootCoordinator.self) private var boot

    @State private var showingImporter = false
    @State private var showingExporter = false
    @State private var exportDocument = ArchiveDocument(data: Data())
    @State private var resultMessage: String?
    @State private var errorMessage: String?
    @State private var showingResetConfirmation = false
    @State private var copiedCount = 0

    private var activeDatasets: [DatasetEntity] { boot.repository.datasets }
    private var history: [DatasetEntity] { boot.store?.allDatasets() ?? [] }

    var body: some View {
        List {
            Section {
                HStack(spacing: 12) {
                    Image(systemName: "internaldrive")
                        .font(.title2)
                        .foregroundStyle(.tint)
                        .accessibilityHidden(true)
                    VStack(alignment: .leading, spacing: 2) {
                        Text("\(activeDatasets.count) активних наборів")
                            .font(.headline)
                        Text("\(boot.repository.regions.count) регіонів · усе зберігається на пристрої")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
                .frame(minHeight: 58)
                .accessibilityElement(children: .combine)
            }

            Section("Активні набори") {
                ForEach(activeDatasets) { dataset in
                    NavigationLink {
                        DatasetDetailView(dataset: dataset)
                    } label: {
                        DatasetRow(dataset: dataset)
                    }
                }
            }

            Section("Обмін даними") {
                Button {
                    showingImporter = true
                } label: {
                    Label("Імпортувати архів JSON…", systemImage: "square.and.arrow.down")
                        .frame(minHeight: 44)
                }
                Button {
                    do {
                        exportDocument = ArchiveDocument(data: try boot.importService.archiveData())
                        showingExporter = true
                    } catch {
                        errorMessage = error.localizedDescription
                    }
                } label: {
                    Label("Експортувати архів JSON…", systemImage: "square.and.arrow.up")
                        .frame(minHeight: 44)
                }
                Button {
                    copyArchive()
                } label: {
                    Label("Скопіювати JSON у буфер", systemImage: "doc.on.doc")
                        .frame(minHeight: 44)
                }
            }

            if let resultMessage {
                Section("Результат") {
                    Label(resultMessage, systemImage: "checkmark.circle.fill")
                        .foregroundStyle(.green)
                        .font(.subheadline)
                }
            }

            Section("Історія") {
                ForEach(history) { dataset in
                    HStack {
                        Image(systemName: dataset.kind.symbolName)
                            .foregroundStyle(.secondary)
                            .accessibilityHidden(true)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(dataset.label).font(.body)
                            Text("\(dataset.origin.label) · \(dataset.dateLabel)")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                        Spacer(minLength: 4)
                        if dataset.isActive {
                            Image(systemName: "checkmark.circle.fill")
                                .foregroundStyle(.green)
                                .accessibilityLabel("Активний")
                        }
                    }
                    .frame(minHeight: 48)
                    .accessibilityElement(children: .combine)
                }
            }

            Section {
                Button(role: .destructive) {
                    showingResetConfirmation = true
                } label: {
                    Label("Відновити вбудовані дані", systemImage: "arrow.counterclockwise")
                        .frame(minHeight: 44)
                }
            } footer: {
                Text("Імпортовані набори буде видалено. Вбудовані знімки залишаються доступними без інтернету.")
            }
        }
        .listStyle(.insetGrouped)
        .navigationTitle("Дані")
        .fileImporter(
            isPresented: $showingImporter,
            allowedContentTypes: [.json],
            allowsMultipleSelection: false
        ) { result in
            handleImport(result)
        }
        .fileExporter(
            isPresented: $showingExporter,
            document: exportDocument,
            contentType: .json,
            defaultFilename: "svitlodash-archive.json"
        ) { result in
            if case .failure(let error) = result { errorMessage = error.localizedDescription }
        }
        .confirmationDialog(
            "Відновити вбудовані дані?",
            isPresented: $showingResetConfirmation,
            titleVisibility: .visible
        ) {
            Button("Відновити", role: .destructive) {
                let count = boot.store?.restoreBundledSeeds() ?? 0
                boot.repository.reload()
                resultMessage = "Відновлено наборів: \(count)"
            }
            Button("Скасувати", role: .cancel) {}
        } message: {
            Text("Поточні імпортовані набори буде видалено з локальної бази.")
        }
        .alert(
            "Помилка",
            isPresented: Binding(
                get: { errorMessage != nil },
                set: { if !$0 { errorMessage = nil } }
            )
        ) {
            Button("ОК", role: .cancel) {}
        } message: {
            Text(errorMessage ?? "")
        }
        .sensoryFeedback(.success, trigger: copiedCount)
    }

    private func handleImport(_ result: Result<[URL], Error>) {
        switch result {
        case .failure(let error):
            errorMessage = error.localizedDescription
        case .success(let urls):
            guard let url = urls.first else { return }
            guard url.startAccessingSecurityScopedResource() else {
                errorMessage = "Немає доступу до вибраного файлу."
                return
            }
            defer { url.stopAccessingSecurityScopedResource() }
            do {
                let data = try Data(contentsOf: url)
                let report = try boot.importService.importData(data)
                boot.repository.reload()
                resultMessage = "Імпортовано \(report.importedCount) наборів. Контрольна сума \(report.checksum.prefix(12))…"
            } catch {
                errorMessage = error.localizedDescription
            }
        }
    }

    private func copyArchive() {
        do {
            let data = try boot.importService.archiveData()
            UIPasteboard.general.string = String(data: data, encoding: .utf8)
            resultMessage = "Архів скопійовано у буфер обміну."
            copiedCount += 1
        } catch {
            errorMessage = error.localizedDescription
        }
    }
}

private struct DatasetRow: View {
    let dataset: DatasetEntity

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: dataset.kind.symbolName)
                .foregroundStyle(.tint)
                .frame(width: 26)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 3) {
                Text(dataset.label).font(.body)
                Text("\(dataset.dateLabel) · \(ByteCountFormatter.string(fromByteCount: Int64(dataset.byteCount), countStyle: .file))")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            Spacer(minLength: 4)
            Text(dataset.origin.label)
                .font(.caption2)
                .foregroundStyle(.secondary)
        }
        .frame(minHeight: 56)
        .accessibilityElement(children: .combine)
        .accessibilityLabel(dataset.label)
        .accessibilityValue("\(dataset.dateLabel), \(dataset.origin.label)")
    }
}

struct DatasetDetailView: View {
    @Environment(BootCoordinator.self) private var boot
    @Environment(\.dismiss) private var dismiss
    let dataset: DatasetEntity

    @State private var showingDeleteConfirmation = false

    private var preview: String {
        guard let text = String(data: dataset.payload, encoding: .utf8) else { return "—" }
        return String(text.prefix(1_200))
    }

    var body: some View {
        List {
            Section("Інформація") {
                LabeledContent("Тип", value: dataset.kind.label)
                LabeledContent("Дата знімка", value: dataset.dateLabel)
                LabeledContent("Походження", value: dataset.origin.label)
                LabeledContent("Розмір", value: ByteCountFormatter.string(fromByteCount: Int64(dataset.byteCount), countStyle: .file))
                LabeledContent("SHA-256", value: String(dataset.checksum.prefix(24)) + "…")
            }
            Section("Фрагмент JSON") {
                Text(preview)
                    .font(.caption.monospaced())
                    .textSelection(.enabled)
            }
            if dataset.origin == .user {
                Section {
                    Button(role: .destructive) {
                        showingDeleteConfirmation = true
                    } label: {
                        Label("Видалити набір", systemImage: "trash")
                            .frame(minHeight: 44)
                    }
                }
            }
        }
        .listStyle(.insetGrouped)
        .navigationTitle(dataset.label)
        .navigationBarTitleDisplayMode(.inline)
        .confirmationDialog(
            "Видалити набір даних?",
            isPresented: $showingDeleteConfirmation,
            titleVisibility: .visible
        ) {
            Button("Видалити", role: .destructive) {
                boot.store?.delete(dataset)
                boot.repository.reload()
                dismiss()
            }
            Button("Скасувати", role: .cancel) {}
        } message: {
            Text("Набір «\(dataset.label)» буде видалено з локальної бази. Цю дію не можна скасувати.")
        }
    }
}
