// /app/faq: import documents and browse published FAQ entries.
import { useCallback, useState } from "react";
import { getPdfImportAvailability } from "@/api/faq";
import { useAuth } from "@/auth/AuthContext";
import { FaqTable } from "@/components/faq/FaqTable";
import { PdfFaqImport } from "@/components/faq/PdfFaqImport";
import { UploadDropzone } from "@/components/faq/UploadDropzone";
import { PageHeader } from "@/components/layout/PageHeader";
import { Card, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { useApiRequest } from "@/hooks/useApiRequest";

export default function FaqPage() {
  const { token } = useAuth();
  // Changed after each successful upload so the table loads again.
  const [refreshKey, setRefreshKey] = useState(0);
  const checkPdf = useCallback(() => getPdfImportAvailability(token), [token]);
  const { data: pdfImport, loading: checkingPdf } = useApiRequest(checkPdf);
  const pdfImportEnabled = !checkingPdf && pdfImport?.enabled === true;
  const refresh = () => setRefreshKey((count) => count + 1);

  return (
    <>
      <PageHeader
        title="FAQ"
        description="Your assistant answers customer questions from these entries, and says so when it doesn't know."
      />
      <div className="flex flex-col gap-10">
        {pdfImportEnabled && <PdfFaqImport token={token} onPublished={refresh} />}
        <Card>
          <CardHeader>
            <CardTitle>Upload CSV</CardTitle>
            <CardDescription>Add new questions or update answers in one go.</CardDescription>
          </CardHeader>
          <UploadDropzone token={token} onUploaded={refresh} />
        </Card>
        <section aria-labelledby="faq-entries-title" className="flex flex-col gap-4">
          <h2 id="faq-entries-title" className="text-xl font-semibold">
            Your entries
          </h2>
          <FaqTable token={token} refreshKey={refreshKey} pdfImportEnabled={pdfImportEnabled} />
        </section>
      </div>
    </>
  );
}
