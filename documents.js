// Speicher fÃ¼r Dateien
let uploadedFiles = [];

// Setup beim Laden
document.addEventListener('DOMContentLoaded', function() {
    setupFileUpload();
});

// File Upload Setup
function setupFileUpload() {
    const dropZone = document.getElementById('dropZone');
    const fileInput = document.getElementById('fileInput');
    
    // Click zum Ã–ffnen
    dropZone.addEventListener('click', () => fileInput.click());
    
    // Drag & Drop
    dropZone.addEventListener('dragover', (e) => {
        e.preventDefault();
        dropZone.classList.add('drag-over');
    });
    
    dropZone.addEventListener('dragleave', () => {
        dropZone.classList.remove('drag-over');
    });
    
    dropZone.addEventListener('drop', (e) => {
        e.preventDefault();
        dropZone.classList.remove('drag-over');
        handleFiles(e.dataTransfer.files);
    });
}

// Dateien verarbeiten
function handleFiles(files) {
    Array.from(files).forEach(file => {
        if (file.size > 50 * 1024 * 1024) {
            alert('Datei zu groÃŸ! Max 50MB.');
            return;
        }
        
        const reader = new FileReader();
        reader.onload = (e) => {
            const fileObj = {
                name: file.name,
                type: file.type,
                size: file.size,
                data: e.target.result,
                id: Date.now() + Math.random()
            };
            
            uploadedFiles.push(fileObj);
            renderFileList();
        };
        
        reader.readAsArrayBuffer(file);
    });
}

// Datei Liste rendern
function renderFileList() {
    const fileList = document.getElementById('fileList');
    
    if (uploadedFiles.length === 0) {
        fileList.innerHTML = '<p>Noch keine Dateien hochgeladen</p>';
        return;
    }
    
    fileList.innerHTML = uploadedFiles.map(file => {
        const icon = getFileIcon(file.type);
        const size = formatFileSize(file.size);
        
        return `
            <div class="file-item">
                <div class="file-item-info" onclick="previewFile(${file.id})">
                    <div class="file-icon">${icon}</div>
                    <div class="file-details">
                        <div class="file-name">${file.name}</div>
                        <div class="file-size">${size}</div>
                    </div>
                </div>
                <div class="file-actions">
                    <button class="file-btn file-btn-view" onclick="previewFile(${file.id})">Vorschau</button>
                    <button class="file-btn file-btn-delete" onclick="deleteFile(${file.id})">LÃ¶schen</button>
                </div>
            </div>
        `;
    }).join('');
}

// Vorschau anzeigen
function previewFile(fileId) {
    const file = uploadedFiles.find(f => f.id === fileId);
    if (!file) return;
    
    const previewArea = document.getElementById('previewArea');
    previewArea.innerHTML = '<p>Laden...</p>';
    
    if (file.type === 'application/pdf') {
        previewPDF(file);
    } else if (file.type === 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet') {
        previewExcel(file);
    } else if (file.type === 'application/vnd.openxmlformats-officedocument.wordprocessingml.document') {
        previewWord(file);
    } else if (file.type === 'text/plain') {
        previewText(file);
    } else {
        previewArea.innerHTML = '<p>Dateityp wird nicht unterstÃ¼tzt.</p>';
    }
}

// PDF Vorschau
function previewPDF(file) {
    const previewArea = document.getElementById('previewArea');
    const arrayBuffer = file.data;
    
    pdfjsLib.getDocument({ data: arrayBuffer }).promise.then(pdf => {
        let html = '<div class="pdf-controls">';
        html += `<p>PDF mit ${pdf.numPages} Seite(n)</p>`;
        html += '</div><div class="pdf-container">';
        
        // Zeige erste 5 Seiten
        const pagesToShow = Math.min(5, pdf.numPages);
        
        for (let pageNum = 1; pageNum <= pagesToShow; pageNum++) {
            html += `<div class="pdf-page" id="page-${pageNum}"></div>`;
        }
        
        html += '</div>';
        previewArea.innerHTML = html;
        
        // Render Seiten
        for (let pageNum = 1; pageNum <= pagesToShow; pageNum++) {
            pdf.getPage(pageNum).then(page => {
                const scale = 1.5;
                const viewport = page.getViewport({ scale: scale });
                const canvas = document.createElement('canvas');
                const context = canvas.getContext('2d');
                canvas.height = viewport.height;
                canvas.width = viewport.width;
                
                page.render({ canvasContext: context, viewport: viewport }).promise.then(() => {
                    document.getElementById(`page-${pageNum}`).appendChild(canvas);
                });
            });
        }
    }).catch(err => {
        previewArea.innerHTML = '<p>Fehler beim Laden der PDF: ' + err.message + '</p>';
    });
}

// Excel Vorschau
function previewExcel(file) {
    const previewArea = document.getElementById('previewArea');
    const arrayBuffer = file.data;
    
    try {
        const workbook = XLSX.read(new Uint8Array(arrayBuffer), { type: 'array' });
        let html = '<div class="excel-container">';
        
        // Zeige alle BlÃ¤tter
        workbook.SheetNames.forEach(sheetName => {
            const sheet = workbook.Sheets[sheetName];
            const data = XLSX.utils.sheet_to_json(sheet, { header: 1 });
            
            html += `<div class="excel-sheet">`;
            html += `<div class="excel-sheet-name">ðŸ“‹ ${sheetName}</div>`;
            html += `<table class="excel-table">`;
            
            data.forEach((row, rowIndex) => {
                html += `<tr>`;
                row.forEach(cell => {
                    const cellHtml = cell === undefined ? '' : String(cell).substring(0, 100);
                    html += `<td>${escapeHtml(cellHtml)}</td>`;
                });
                html += `</tr>`;
                
                // Max 50 Zeilen pro Blatt
                if (rowIndex >= 50) {
                    html += `<tr><td colspan="100"><em>... weitere Zeilen nicht angezeigt</em></td></tr>`;
                    return;
                }
            });
            
            html += `</table></div>`;
        });
        
        html += '</div>';
        previewArea.innerHTML = html;
    } catch (err) {
        previewArea.innerHTML = '<p>Fehler beim Laden der Excel-Datei: ' + err.message + '</p>';
    }
}

// Word Vorschau
function previewWord(file) {
    const previewArea = document.getElementById('previewArea');
    const arrayBuffer = file.data;
    
    mammoth.extractRawText({ arrayBuffer: arrayBuffer })
        .then(result => {
            const text = result.value;
            previewArea.innerHTML = `<div class="word-container">
                <div class="word-content">${escapeHtml(text).replace(/\n/g, '<br>')}</div>
            </div>`;
        })
        .catch(err => {
            previewArea.innerHTML = '<p>Fehler beim Laden der Word-Datei: ' + err.message + '</p>';
        });
}

// Text Vorschau
function previewText(file) {
    const previewArea = document.getElementById('previewArea');
    const text = new TextDecoder().decode(new Uint8Array(file.data));
    previewArea.innerHTML = `<div class="text-container">${escapeHtml(text)}</div>`;
}

// Datei lÃ¶schen
function deleteFile(fileId) {
    if (confirm('MÃ¶chtest du diese Datei lÃ¶schen?')) {
        uploadedFiles = uploadedFiles.filter(f => f.id !== fileId);
        renderFileList();
        document.getElementById('previewArea').innerHTML = '<p class="preview-placeholder">WÃ¤hle eine Datei um die Vorschau zu sehen</p>';
    }
}

// Hilfsfunktionen
function getFileIcon(type) {
    if (type === 'application/pdf') return 'ðŸ“„';
    if (type === 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet') return 'ðŸ“Š';
    if (type === 'application/vnd.openxmlformats-officedocument.wordprocessingml.document') return 'ðŸ“';
    if (type === 'text/plain') return 'ðŸ“ƒ';
    return 'ðŸ“';
}

function formatFileSize(bytes) {
    if (bytes === 0) return '0 Bytes';
    const k = 1024;
    const sizes = ['Bytes', 'KB', 'MB', 'GB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return Math.round(bytes / Math.pow(k, i) * 100) / 100 + ' ' + sizes[i];
}

function escapeHtml(text) {
    const map = {
        '&': '&amp;',
        '<': '&lt;',
        '>': '&gt;',
        '"': '&quot;',
        "'": '&#039;'
    };
    return String(text).replace(/[&<>"']/g, m => map[m]);
}

// Handle File Input Change
function handleFileSelect(event) {
    handleFiles(event.target.files);
    event.target.value = ''; // Reset input
}
