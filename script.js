// Ansicht wechseln
function switchView(viewName, button) {
    // Views verstecken
    document.querySelectorAll('.view-section').forEach(view => {
        view.classList.remove('active');
    });
    
    // Buttons updaten
    document.querySelectorAll('.nav-btn').forEach(btn => {
        btn.classList.remove('active');
    });
    
    // Neue View anzeigen
    document.getElementById(viewName + '-view').classList.add('active');
    if (button) {
        button.classList.add('active');
    } else {
        const matchingButton = Array.from(document.querySelectorAll('.nav-btn'))
            .find(btn => btn.dataset.view === viewName);
        if (matchingButton) matchingButton.classList.add('active');
    }

    if (viewName === 'scanner' && typeof loadNetworkInfo === 'function') {
        loadNetworkInfo();
    }
}

// Lokaler Speicher fÃ¼r Notizen
let notizen = [];
let aktuelleKategorie = 'alle';
let suchText = '';

// Beim Laden der Seite
document.addEventListener('DOMContentLoaded', function() {
    notizen = JSON.parse(localStorage.getItem('notizen')) || [];
    renderNotizen();
});

// Neue Notiz hinzufÃ¼gen
function notizHinzufuegen() {
    const titel = document.getElementById('notizTitel').value.trim();
    const inhalt = document.getElementById('notizInhalt').value.trim();
    const kategorie = document.getElementById('notizKategorie').value;

    if (!titel) {
        alert('Bitte geben Sie einen Titel ein!');
        return;
    }

    const neueNotiz = {
        id: Date.now(),
        titel: titel,
        inhalt: inhalt,
        kategorie: kategorie,
        datum: new Date().toLocaleDateString('de-DE', { 
            year: 'numeric', 
            month: '2-digit', 
            day: '2-digit',
            hour: '2-digit',
            minute: '2-digit'
        })
    };

    notizen.unshift(neueNotiz);
    localStorage.setItem('notizen', JSON.stringify(notizen));
    
    // Form leeren
    document.getElementById('notizTitel').value = '';
    document.getElementById('notizInhalt').value = '';
    document.getElementById('notizKategorie').value = 'notiz';
    
    renderNotizen();
}

// Notiz lÃ¶schen
function notizLoeschen(id) {
    if (confirm('MÃ¶chten Sie diese Notiz wirklich lÃ¶schen?')) {
        notizen = notizen.filter(n => n.id !== id);
        localStorage.setItem('notizen', JSON.stringify(notizen));
        renderNotizen();
    }
}

// Filter nach Kategorie
function filterKategorie(kategorie) {
    aktuelleKategorie = kategorie;
    
    // Buttons updaten
    document.querySelectorAll('.filter-btn').forEach(btn => {
        btn.classList.remove('active');
    });
    event.target.classList.add('active');
    
    renderNotizen();
}

// Nach Text filtern
function filterNotizen() {
    suchText = document.getElementById('suchfeld').value.toLowerCase();
    renderNotizen();
}

// Notizen rendern
function renderNotizen() {
    const container = document.getElementById('notizenContainer');
    const emptyState = document.getElementById('emptyState');
    
    let gefiltert = notizen;
    
    // Nach Kategorie filtern
    if (aktuelleKategorie !== 'alle') {
        gefiltert = gefiltert.filter(n => n.kategorie === aktuelleKategorie);
    }
    
    // Nach Suchtext filtern
    if (suchText) {
        gefiltert = gefiltert.filter(n => 
            n.titel.toLowerCase().includes(suchText) ||
            n.inhalt.toLowerCase().includes(suchText)
        );
    }
    
    container.innerHTML = '';
    
    if (gefiltert.length === 0) {
        emptyState.classList.add('active');
        return;
    }
    
    emptyState.classList.remove('active');
    
    gefiltert.forEach(notiz => {
        const kategorie = notiz.kategorie || 'notiz';
        const icon = getKategorieIcon(kategorie);
        
        const notizEl = document.createElement('div');
        notizEl.className = `notiz-card kategorie-${kategorie}`;
        notizEl.innerHTML = `
            <div class="notiz-header">
                <div style="flex: 1;">
                    <h3>${escapeHtml(notiz.titel)}</h3>
                    <span class="notiz-datum">${notiz.datum}</span>
                </div>
                <button onclick="notizLoeschen(${notiz.id})" class="btn-delete" title="LÃ¶schen">âœ•</button>
            </div>
            <div class="notiz-inhalt">
                ${escapeHtml(notiz.inhalt)}
            </div>
            <div style="padding: 0 20px 15px;">
                <span class="notiz-kategorie-badge ${kategorie}">${icon} ${getKategorieName(kategorie)}</span>
            </div>
        `;
        
        container.appendChild(notizEl);
    });
}

// Kategorie Icon
function getKategorieIcon(kategorie) {
    const icons = {
        'notiz': 'ðŸ“',
        'todo': 'âœ“',
        'idee': 'ðŸ’¡',
        'wichtig': 'âš ï¸'
    };
    return icons[kategorie] || 'ðŸ“';
}

// Kategorie Name
function getKategorieName(kategorie) {
    const names = {
        'notiz': 'Notiz',
        'todo': 'Todo',
        'idee': 'Idee',
        'wichtig': 'Wichtig'
    };
    return names[kategorie] || 'Notiz';
}

// HTML Sicherheit
function escapeHtml(text) {
    const map = {
        '&': '&amp;',
        '<': '&lt;',
        '>': '&gt;',
        '"': '&quot;',
        "'": '&#039;'
    };
    return text.replace(/[&<>"']/g, m => map[m]);
}

// Enter zum Speichern
document.addEventListener('keydown', function(e) {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
        notizHinzufuegen();
    }
});

// Alte Funktionen (deprecated) - nur fÃ¼r KompatibilitÃ¤t
function notizErstellen() { notizHinzufuegen(); }
function listehinzufuegen() { return; }
function listenelemUmschalten() { return; }
function listenelemLoeschen() { return; }
function kommentarHinzufuegen() { return; }
function kommentarLoeschen() { return; }
