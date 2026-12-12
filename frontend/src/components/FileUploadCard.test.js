import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import FileUploadCard from '@/components/FileUploadCard';
import { uploadWithProgress } from '@/utils/uploadWithProgress';
import { fetchWithAuth } from '@/utils/api';

jest.mock('@/utils/uploadWithProgress');
jest.mock('@/utils/api');

jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

describe('FileUploadCard drop-first auto-classification', () => {
  const baseProps = {
    trustId: 't-123',
    onUploadComplete: jest.fn(),
    onCancel: jest.fn(),
  };

  beforeEach(() => {
    jest.clearAllMocks();
    uploadWithProgress.mockReset();
    fetchWithAuth.mockReset();
  });

  const pickFile = () => {
    const file = new File(['blob'], 'My-Document.pdf', { type: 'application/pdf' });
    const input = document.querySelector('input[type="file"]');
    fireEvent.change(input, { target: { files: [file] } });
    return file;
  };

  it('uploads immediately with category other and no pre-upload form', async () => {
    uploadWithProgress.mockResolvedValue({
      ok: true,
      status: 200,
      data: {
        doc_id: 'd1',
        doc_category: 'tax_return',
        doc_classified_via: 'content',
        doc_classification_confidence: 0.92,
        doc_needs_review: false,
        doc_classification_reason: 'Detected Form 1041',
      },
    });

    render(<FileUploadCard {...baseProps} />);
    pickFile();

    await waitFor(() => expect(uploadWithProgress).toHaveBeenCalledTimes(1));
    const formDataArg = uploadWithProgress.mock.calls[0][0].formData;
    // category should be 'other'
    expect(formDataArg.get('category')).toBe('other');
    // title defaulted to filename stem
    expect(formDataArg.get('title')).toBe('My Document');
  });

  it('renders confirm chip with doc_category label after high-confidence upload', async () => {
    uploadWithProgress.mockResolvedValue({
      ok: true,
      status: 200,
      data: {
        doc_id: 'd2',
        doc_category: 'tax_return',
        doc_classified_via: 'content',
        doc_classification_confidence: 0.92,
        doc_needs_review: false,
      },
    });

    render(<FileUploadCard {...baseProps} />);
    pickFile();

    await waitFor(() => expect(screen.getByText(/Filed under/)).toBeInTheDocument());
    expect(screen.getByText(/Tax Return/)).toBeInTheDocument();
    expect(screen.getByText('Change')).toBeInTheDocument();
    expect(screen.getByText('Looks Good')).toBeInTheDocument();
  });

  it('shows compact picker when doc_needs_review is true', async () => {
    uploadWithProgress.mockResolvedValue({
      ok: true,
      status: 200,
      data: {
        doc_id: 'd3',
        doc_category: 'trust_instrument',
        doc_classified_via: 'vision',
        doc_classification_confidence: 0.85,
        doc_needs_review: true,
      },
    });

    render(<FileUploadCard {...baseProps} />);
    pickFile();

    await waitFor(() => expect(screen.getByText(/needs a quick review/)).toBeInTheDocument());
    expect(screen.getByText('Save')).toBeInTheDocument();
    // title prefilled with filename stem
    const titleInput = screen.getByPlaceholderText('Document title');
    expect(titleInput.value).toBe('My Document');
    // Save button confirms picker rendered
    expect(screen.getByText('Save')).toBeInTheDocument();
  });

  it('shows compact picker when doc_category is missing', async () => {
    uploadWithProgress.mockResolvedValue({
      ok: true,
      status: 200,
      data: {
        doc_id: 'd4',
        doc_category: null,
        doc_classified_via: null,
        doc_classification_confidence: null,
        doc_needs_review: false,
        doc_classification_reason: 'Could not classify',
      },
    });

    render(<FileUploadCard {...baseProps} />);
    pickFile();

    await waitFor(() => expect(screen.getByText(/Confidence is a bit low/)).toBeInTheDocument());
    expect(screen.getByText('Save')).toBeInTheDocument();
  });

  it('shows compact picker when confidence is below 0.6', async () => {
    uploadWithProgress.mockResolvedValue({
      ok: true,
      status: 200,
      data: {
        doc_id: 'd5',
        doc_category: 'other',
        doc_classified_via: 'filename',
        doc_classification_confidence: 0.45,
        doc_needs_review: false,
      },
    });

    render(<FileUploadCard {...baseProps} />);
    pickFile();

    await waitFor(() => expect(screen.getByText(/Confidence is a bit low/)).toBeInTheDocument());
  });

  it('opens picker when Change is clicked on confirm chip', async () => {
    uploadWithProgress.mockResolvedValue({
      ok: true,
      status: 200,
      data: {
        doc_id: 'd6',
        doc_category: 'tax_return',
        doc_classified_via: 'content',
        doc_classification_confidence: 0.92,
        doc_needs_review: false,
      },
    });

    render(<FileUploadCard {...baseProps} />);
    pickFile();

    await waitFor(() => expect(screen.getByText('Change')).toBeInTheDocument());
    fireEvent.click(screen.getByText('Change'));

    await waitFor(() => expect(screen.getByText('Save')).toBeInTheDocument());
  });

  it('calls onUploadComplete with success shape after Looks Good', async () => {
    uploadWithProgress.mockResolvedValue({
      ok: true,
      status: 200,
      data: {
        doc_id: 'd7',
        doc_category: 'tax_return',
        doc_classified_via: 'content',
        doc_classification_confidence: 0.92,
        doc_needs_review: false,
      },
    });

    render(<FileUploadCard {...baseProps} />);
    pickFile();

    await waitFor(() => expect(screen.getByText('Looks Good')).toBeInTheDocument());
    fireEvent.click(screen.getByText('Looks Good'));

    await waitFor(() => expect(baseProps.onUploadComplete).toHaveBeenCalled());
    const result = baseProps.onUploadComplete.mock.calls[0][0];
    expect(result.success).toBe(true);
    expect(result.docId).toBe('d7');
    expect(result.title).toBeDefined();
    expect(result.category).toBe('tax_return');
  });

  it('calls onUploadComplete with error shape on upload failure', async () => {
    uploadWithProgress.mockResolvedValue({
      ok: false,
      status: 500,
      data: { detail: 'Server error' },
    });

    render(<FileUploadCard {...baseProps} />);
    pickFile();

    await waitFor(() => expect(baseProps.onUploadComplete).toHaveBeenCalled());
    const result = baseProps.onUploadComplete.mock.calls[0][0];
    expect(result.success).toBe(false);
    expect(result.error).toContain('Server error');
  });

  it('persists picker changes via PATCH /vault/documents/{doc_id} on Save', async () => {
    uploadWithProgress.mockResolvedValue({
      ok: true,
      status: 200,
      data: {
        doc_id: 'd8',
        doc_category: 'tax_return',
        doc_classified_via: 'content',
        doc_classification_confidence: 0.45,
        doc_needs_review: false,
      },
    });
    fetchWithAuth.mockResolvedValue({ ok: true, json: async () => ({ message: 'Document updated' }) });

    render(<FileUploadCard {...baseProps} />);
    pickFile();

    await waitFor(() => expect(screen.getByText('Save')).toBeInTheDocument());
    fireEvent.click(screen.getByText('Save'));

    await waitFor(() => expect(fetchWithAuth).toHaveBeenCalled());
    expect(fetchWithAuth.mock.calls[0][0]).toContain('/vault/documents/d8');
    const body = JSON.parse(fetchWithAuth.mock.calls[0][1].body);
    expect(body.title).toBe('My Document');
    expect(body.category).toBe('tax_return');
  });
});
