import { apiRequest } from './apiClient';

export const carriersApi = {
  async listCarriers() {
    return apiRequest('/carriers');
  },

  async searchProducts({ carrierId = null, specialtyLine = '', q = '' } = {}) {
    const params = new URLSearchParams();
    if (carrierId) params.set('carrier_id', String(carrierId));
    if (specialtyLine) params.set('specialty_line', specialtyLine);
    if (q && q.trim()) params.set('q', q.trim());
    const qs = params.toString();
    return apiRequest(`/carriers/products${qs ? `?${qs}` : ''}`);
  },

  async getProductDetail(productId) {
    return apiRequest(`/carriers/products/${productId}`);
  },

  async downloadWordingPdf(wordingId, filename = 'wording.pdf') {
    const blob = await apiRequest(`/carriers/wordings/${wordingId}/pdf`, {
      responseType: 'blob',
    });
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename || `wording_${wordingId}.pdf`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => window.URL.revokeObjectURL(url), 10000);
  },

  async openWordingPdfInNewTab(wordingId) {
    const blob = await apiRequest(`/carriers/wordings/${wordingId}/pdf`, {
      responseType: 'blob',
    });
    const url = window.URL.createObjectURL(blob);
    window.open(url, '_blank', 'noopener,noreferrer');
    setTimeout(() => window.URL.revokeObjectURL(url), 60000);
  },

  async queryCoverage({ question, carrierId = null, productId = null, topK = 6 }) {
    return apiRequest('/carriers/query', {
      method: 'POST',
      body: JSON.stringify({
        question,
        carrier_id: carrierId,
        product_id: productId,
        top_k: topK,
      }),
    });
  },
};
