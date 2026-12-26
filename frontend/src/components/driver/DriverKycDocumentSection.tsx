import { useId, useRef, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Download,
  FileText,
  History,
  Upload,
} from "lucide-react";
import { downloadDriverDocumentBlob } from "@/api/driver/documents";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  useDriverDocumentsQuery,
  useReplaceDriverDocumentMutation,
  useReplaceVehicleDocumentMutation,
  useUploadDriverDocumentMutation,
  useUploadVehicleDocumentMutation,
  useVehicleDocumentsQuery,
} from "@/hooks/driver/useDriverDocuments";
import {
  formatKycFileSize,
  formatKycStatusLabel,
  kycStatusBadgeVariant,
  triggerBlobDownload,
  validateKycFile,
} from "@/lib/kycValidation";
import { extractApiErrorMessage } from "@/lib/validation";
import type { KycDocumentCategory, KycDocumentRead } from "@/types/documents";

interface DriverKycDocumentSectionProps {
  ownerType: "driver" | "vehicle";
  category: KycDocumentCategory;
  title: string;
  description: string;
  vehicleId?: string;
  compact?: boolean;
}

export function DriverKycDocumentSection({
  ownerType,
  category,
  title,
  description,
  vehicleId = "",
  compact = false,
}: DriverKycDocumentSectionProps) {
  const fileInputId = useId();
  const expiryInputId = useId();
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const [includeHistory, setIncludeHistory] = useState(false);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [expiresAt, setExpiresAt] = useState("");
  const [uploadProgress, setUploadProgress] = useState<number | null>(null);
  const [feedbackSuccess, setFeedbackSuccess] = useState<string | null>(null);
  const [feedbackError, setFeedbackError] = useState<string | null>(null);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);

  const driverDocsQuery = useDriverDocumentsQuery(
    includeHistory,
    ownerType === "driver",
  );
  const vehicleDocsQuery = useVehicleDocumentsQuery(
    vehicleId,
    includeHistory,
    ownerType === "vehicle" && Boolean(vehicleId),
  );

  const uploadDriverMutation = useUploadDriverDocumentMutation();
  const replaceDriverMutation = useReplaceDriverDocumentMutation();
  const uploadVehicleMutation = useUploadVehicleDocumentMutation(vehicleId);
  const replaceVehicleMutation = useReplaceVehicleDocumentMutation(vehicleId);

  const activeQuery = ownerType === "driver" ? driverDocsQuery : vehicleDocsQuery;
  const allDocs = (activeQuery.data?.items ?? []).filter(
    (doc) => doc.document_category === category,
  );
  const currentDoc: KycDocumentRead | undefined = allDocs.find(
    (doc) => doc.is_current,
  );
  const historyDocs = allDocs.filter((doc) => !doc.is_current);

  const isUploading =
    uploadDriverMutation.isPending ||
    replaceDriverMutation.isPending ||
    uploadVehicleMutation.isPending ||
    replaceVehicleMutation.isPending;

  const handleFileChange = (event: React.ChangeEvent<HTMLInputElement>) => {
    setFeedbackError(null);
    setFeedbackSuccess(null);
    const file = event.target.files?.[0] ?? null;
    if (!file) {
      setSelectedFile(null);
      return;
    }
    const validationError = validateKycFile(file);
    if (validationError) {
      setSelectedFile(null);
      setFeedbackError(validationError);
      return;
    }
    setSelectedFile(file);
  };

  const handleUploadOrReplace = async (event: React.FormEvent) => {
    event.preventDefault();
    setFeedbackError(null);
    setFeedbackSuccess(null);

    const validationError = validateKycFile(selectedFile);
    if (validationError || !selectedFile) {
      setFeedbackError(validationError ?? "Please select a file.");
      return;
    }

    setUploadProgress(0);
    try {
      if (currentDoc) {
        if (ownerType === "driver") {
          await replaceDriverMutation.mutateAsync({
            documentId: currentDoc.id,
            file: selectedFile,
            expiresAt: expiresAt || undefined,
            onProgress: setUploadProgress,
          });
        } else {
          await replaceVehicleMutation.mutateAsync({
            documentId: currentDoc.id,
            file: selectedFile,
            expiresAt: expiresAt || undefined,
            onProgress: setUploadProgress,
          });
        }
        setFeedbackSuccess(
          `${title} replaced (v${currentDoc.version + 1}) and queued for review.`,
        );
      } else {
        if (ownerType === "driver") {
          await uploadDriverMutation.mutateAsync({
            category,
            file: selectedFile,
            expiresAt: expiresAt || undefined,
            onProgress: setUploadProgress,
          });
        } else {
          await uploadVehicleMutation.mutateAsync({
            category,
            file: selectedFile,
            expiresAt: expiresAt || undefined,
            onProgress: setUploadProgress,
          });
        }
        setFeedbackSuccess(`${title} uploaded and queued for review.`);
      }
      setSelectedFile(null);
      setExpiresAt("");
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
    } catch (err) {
      setFeedbackError(extractApiErrorMessage(err));
    } finally {
      setUploadProgress(null);
    }
  };

  const handleDownload = async (doc: KycDocumentRead) => {
    setFeedbackError(null);
    setDownloadingId(doc.id);
    try {
      const blob = await downloadDriverDocumentBlob(doc.id);
      triggerBlobDownload(blob, doc.original_filename, false);
    } catch (err) {
      setFeedbackError(extractApiErrorMessage(err));
    } finally {
      setDownloadingId(null);
    }
  };

  return (
    <div
      className={
        compact
          ? "flex flex-col gap-3 rounded-md border border-border bg-muted/20 p-3"
          : "flex flex-col gap-4"
      }
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h4 className="flex items-center gap-2 text-title-sm font-semibold text-foreground">
            <FileText className="h-4 w-4 text-primary" aria-hidden="true" />
            {title}
          </h4>
          <p className="text-body-sm text-secondary-text">{description}</p>
        </div>
        {currentDoc ? (
          <Badge variant={kycStatusBadgeVariant(currentDoc.status)}>
            {formatKycStatusLabel(currentDoc.status)} • v{currentDoc.version}
          </Badge>
        ) : (
          <Badge variant="neutral">Not Uploaded</Badge>
        )}
      </div>

      {activeQuery.isLoading ? (
        <p className="text-body-sm text-secondary-text">Loading document status...</p>
      ) : activeQuery.isError ? (
        <div
          role="alert"
          className="flex items-center gap-2 rounded border border-danger/30 bg-danger-container p-2.5 text-body-sm text-danger-on-container"
        >
          <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{extractApiErrorMessage(activeQuery.error)}</span>
        </div>
      ) : null}

      {currentDoc ? (
        <div className="flex flex-col gap-2 rounded border border-border bg-background p-3 text-body-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="min-w-0">
              <p className="truncate font-medium text-foreground">
                {currentDoc.original_filename}
              </p>
              <p className="text-label-sm text-secondary-text">
                {currentDoc.content_type} • {formatKycFileSize(currentDoc.file_size_bytes)}
                {currentDoc.expires_at ? ` • Expires ${currentDoc.expires_at}` : ""}
              </p>
            </div>
            <div className="flex items-center gap-2">
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={downloadingId === currentDoc.id}
                onClick={() => {
                  void handleDownload(currentDoc);
                }}
              >
                <Download className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                {downloadingId === currentDoc.id ? "Downloading..." : "Download"}
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => setIncludeHistory((prev) => !prev)}
              >
                <History className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                {includeHistory ? "Hide History" : "History"}
              </Button>
            </div>
          </div>

          {currentDoc.status === "rejected" && currentDoc.rejection_reason ? (
            <div
              role="alert"
              className="rounded border border-danger/30 bg-danger-container px-3 py-2 text-body-sm text-danger-on-container"
            >
              Rejection reason: {currentDoc.rejection_reason}
            </div>
          ) : null}
        </div>
      ) : null}

      {includeHistory && historyDocs.length > 0 ? (
        <div className="flex flex-col gap-1.5 rounded border border-border bg-background p-2.5 text-label-sm">
          <p className="font-medium text-secondary-text">Previous Versions</p>
          {historyDocs.map((doc) => (
            <div
              key={doc.id}
              className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-1.5"
            >
              <span className="text-foreground">
                v{doc.version} • {doc.original_filename} (
                {formatKycFileSize(doc.file_size_bytes)})
              </span>
              <div className="flex items-center gap-2">
                <Badge variant={kycStatusBadgeVariant(doc.status)}>
                  {formatKycStatusLabel(doc.status)}
                </Badge>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  disabled={downloadingId === doc.id}
                  onClick={() => {
                    void handleDownload(doc);
                  }}
                >
                  Download
                </Button>
              </div>
            </div>
          ))}
        </div>
      ) : includeHistory && currentDoc && !activeQuery.isLoading ? (
        <p className="text-label-sm text-secondary-text">
          No superseded versions recorded.
        </p>
      ) : null}

      {feedbackError ? (
        <div
          role="alert"
          className="flex items-center gap-2 rounded border border-danger/30 bg-danger-container p-2.5 text-body-sm text-danger-on-container"
        >
          <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{feedbackError}</span>
        </div>
      ) : null}

      {feedbackSuccess ? (
        <div
          role="status"
          className="flex items-center gap-2 rounded border border-success/30 bg-success-container p-2.5 text-body-sm text-success-on-container"
        >
          <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{feedbackSuccess}</span>
        </div>
      ) : null}

      <form
        onSubmit={(e) => {
          void handleUploadOrReplace(e);
        }}
        className="flex flex-col gap-2.5"
      >
        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-12">
          <div className="flex flex-col gap-1 sm:col-span-7">
            <label
              htmlFor={fileInputId}
              className="text-label-sm font-medium text-foreground"
            >
              {currentDoc ? "Replace with new file" : "Select file"} (JPEG, PNG, PDF • max 5 MB)
            </label>
            <input
              ref={fileInputRef}
              id={fileInputId}
              type="file"
              accept=".jpg,.jpeg,.png,.pdf,image/jpeg,image/png,application/pdf"
              disabled={isUploading}
              onChange={handleFileChange}
              className="block w-full rounded border border-input bg-background px-2.5 py-1.5 text-body-sm text-foreground file:mr-3 file:rounded file:border-0 file:bg-primary/10 file:px-2.5 file:py-1 file:text-label-sm file:font-medium file:text-primary"
            />
          </div>
          <div className="flex flex-col gap-1 sm:col-span-5">
            <label
              htmlFor={expiryInputId}
              className="text-label-sm font-medium text-foreground"
            >
              Expiry Date (optional)
            </label>
            <input
              id={expiryInputId}
              type="date"
              value={expiresAt}
              disabled={isUploading}
              onChange={(e) => setExpiresAt(e.target.value)}
              className="w-full rounded border border-input bg-background px-2.5 py-1.5 text-body-sm text-foreground"
            />
          </div>
        </div>

        {selectedFile ? (
          <p className="text-label-sm text-secondary-text">
            Selected: {selectedFile.name} ({formatKycFileSize(selectedFile.size)})
          </p>
        ) : null}

        {uploadProgress !== null ? (
          <div className="flex flex-col gap-1" aria-label="Upload progress">
            <div className="h-2 w-full overflow-hidden rounded bg-muted">
              <div
                className="h-full bg-primary transition-all"
                style={{ width: `${uploadProgress}%` }}
              />
            </div>
            <span className="text-label-sm text-secondary-text">
              Uploading... {uploadProgress}%
            </span>
          </div>
        ) : null}

        <div>
          <Button
            type="submit"
            variant={currentDoc ? "secondary" : "default"}
            size="sm"
            disabled={isUploading || !selectedFile}
          >
            <Upload className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
            {isUploading
              ? "Uploading..."
              : currentDoc
                ? "Replace Document"
                : "Upload Document"}
          </Button>
        </div>
      </form>
    </div>
  );
}
