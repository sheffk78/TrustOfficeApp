import React from 'react';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { useVaultUpload } from '../useVaultUpload';
import VaultAddForm from '../VaultAddForm';
import { uploadWithProgress } from '@/utils/uploadWithProgress';

jest.mock('@/utils/uploadWithProgress');
jest.mock('@/utils/api', () => ({ fetchWithAuth: jest.fn() }));
jest.mock('sonner', () => ({ toast: { success: jest.fn(), error: jest.fn() } }));
jest.mock('../vaultConstants', () => ({
  ACCEPTED_TYPES: '.pdf',
  STORAGE_PROVIDERS: [],
  DOC_CATEGORIES: { trust_instrument: 'Trust Instrument', tax_return: 'Tax Return' },
  INITIAL_FORM: { title: '', category: 'trust_instrument', date: '', description: '', storage_provider: 'google_drive', storage_url: '', storage_path: '', file_name: '', tags: '', expiration_date: '', needs_renewal: false },
}));

function TestHarness({ selectedTrust, uploadResultOverrides = {} }) {
  const upload = useVaultUpload(selectedTrust, jest.fn());

  // Inject a synthetic uploadResult for UI tests
  React.useEffect(() => {
    if (uploadResultOverrides.synthetic) {
      // We can't directly set internal state; instead we'll render VaultAddForm
      // with the values exposed from the hook by driving the upload.
    }
  }, []);

  return (
    <VaultAddForm
      addMode="upload"
      setAddMode={jest.fn()}
      form={upload.form}
      setForm={upload.setForm}
      uploadFile={upload.uploadFile}
      handleFileSelect={upload.handleFileSelect}
      clearUploadFile={upload.clearUploadFile}
      handleUpload={upload.handleUpload}
      addDocument={upload.addDocument}
      uploading={upload.uploading}
      uploadProgress={upload.uploadProgress}
      uploadError={upload.uploadError}
      resetForm={upload.resetForm}
      fileInputRef={upload.fileInputRef}
      categories={{ trust_instrument: 'Trust Instrument', tax_return: 'Tax Return' }}
      uploadResult={upload.uploadResult}
      confirmAutoCategory={upload.confirmAutoCategory}
      overrideCategory={upload.overrideCategory}
      dismissUploadResult={upload.dismissUploadResult}
      openCategoryPicker={upload.openCategoryPicker}
    />
  );
}

describe('BackendLane A auto-classification review flow', () => {
  const selectedTrust = { trust_id: 't1' };

  beforeEach(() => {
    jest.clearAllMocks();
    uploadWithProgress.mockReset();
  });

  it('legacy path: no auto fields → uploadResult stays null, form resets after success', async () => {
    uploadWithProgress.mockResolvedValue({ ok: true, status: 200, data: { doc_id: 'd1' } });

    render(<TestHarness selectedTrust={selectedTrust} />);

    // Pick a file via synthetic event
    const file = new File(['blob'], 'test.pdf', { type: 'application/pdf' });
    await act(async () => {
      const input = document.querySelector('input[type="file"]');
      fireEvent.change(input, { target: { files: [file] } });
    });

    await act(async () => {
      fireEvent.click(screen.getByText('Upload to Vault'));
    });

    await waitFor(() => expect(screen.queryByText('Upload complete!')).not.toBeInTheDocument());
    // Form should reset → upload file no longer shown
    await waitFor(() => expect(screen.queryByText('test.pdf')).not.toBeInTheDocument());
  });

  it('high-confidence auto-classification → compact confirm chip', async () => {
    uploadWithProgress.mockResolvedValue({
      ok: true, status: 200,
      data: {
        doc_id: 'd2',
        doc_category: 'tax_return',
        doc_classified_via: 'content',
        doc_classification_confidence: 0.92,
        doc_needs_review: false,
      },
    });

    render(<TestHarness selectedTrust={selectedTrust} />);

    const file = new File(['blob'], 'test.pdf', { type: 'application/pdf' });
    await act(async () => {
      fireEvent.change(document.querySelector('input[type="file"]'), { target: { files: [file] } });
    });

    await act(async () => {
      fireEvent.click(screen.getByText('Upload to Vault'));
    });

    await waitFor(() => expect(screen.getByText(/Filed under/)).toBeInTheDocument());
    expect(screen.getByText(/Tax Return/)).toBeInTheDocument();
    expect(screen.getByText('Change')).toBeInTheDocument();
    expect(screen.getByText(/via content/)).toBeInTheDocument();
    expect(screen.getByText('Looks Good')).toBeInTheDocument();
  });

  it('low-confidence auto-classification → opens picker pre-selected to AI suggestion', async () => {
    uploadWithProgress.mockResolvedValue({
      ok: true, status: 200,
      data: {
        doc_id: 'd3',
        doc_category: 'tax_return',
        doc_classified_via: 'filename',
        doc_classification_confidence: 0.45,
        doc_needs_review: false,
      },
    });

    render(<TestHarness selectedTrust={selectedTrust} />);

    const file = new File(['blob'], 'test.pdf', { type: 'application/pdf' });
    await act(async () => {
      fireEvent.change(document.querySelector('input[type="file"]'), { target: { files: [file] } });
    });

    await act(async () => {
      fireEvent.click(screen.getByText('Upload to Vault'));
    });

    await waitFor(() => expect(screen.getByText(/Confidence is a bit low/)).toBeInTheDocument());
    expect(screen.getByText('Confirm Category')).toBeInTheDocument();
    // AI suggestion label should be visible in the review block
    expect(screen.getByText(/AI suggested:/)).toBeInTheDocument();
  });

  it('needs_review flag → opens picker with warning banner', async () => {
    uploadWithProgress.mockResolvedValue({
      ok: true, status: 200,
      data: {
        doc_id: 'd4',
        doc_category: 'trust_instrument',
        doc_classified_via: 'vision',
        doc_classification_confidence: 0.85,
        doc_needs_review: true,
      },
    });

    render(<TestHarness selectedTrust={selectedTrust} />);

    const file = new File(['blob'], 'test.pdf', { type: 'application/pdf' });
    await act(async () => {
      fireEvent.change(document.querySelector('input[type="file"]'), { target: { files: [file] } });
    });

    await act(async () => {
      fireEvent.click(screen.getByText('Upload to Vault'));
    });

    await waitFor(() => expect(screen.getByText(/needs a quick review/)).toBeInTheDocument());
    expect(screen.getByText('Confirm Category')).toBeInTheDocument();
  });
});
