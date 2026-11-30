// Netzwerk Informationen laden
function loadNetworkInfo() {
    const infoBox = document.getElementById('networkInfo');
    
    // Versuche IP Ã¼ber WebRTC zu bekommen
    getLocalIP().then(ip => {
        infoBox.innerHTML = `
            <p><strong>Lokale IP:</strong> ${ip}</p>
            <p><strong>Browser:</strong> ${getBrowserInfo()}</p>
            <p><strong>Status:</strong> Online âœ“</p>
        `;
    }).catch(() => {
        infoBox.innerHTML = `
            <p><strong>Status:</strong> Keine Netzwerk-Informationen verfÃ¼gbar</p>
            <p>Der Browser blockiert den Zugriff auf lokale IP-Adressen aus SicherheitsgrÃ¼nden.</p>
        `;
    });
}

// Lokale IP via WebRTC ermitteln
function getLocalIP() {
    return new Promise((resolve, reject) => {
        const pc = new RTCPeerConnection({ iceServers: [] });
        const noop = () => {};
        const ipRegex = /([0-9]{1,3}(\.[0-9]{1,3}){3})/;
        let foundIp = false;
        
        pc.createDataChannel('');
        pc.createOffer().then(offer => pc.setLocalDescription(offer)).catch(noop);
        
        pc.onicecandidate = (ice) => {
            if (!ice || !ice.candidate) return;
            const ipAddress = ipRegex.exec(ice.candidate.candidate);
            if (ipAddress && !foundIp) {
                foundIp = true;
                resolve(ipAddress[1]);
                pc.close();
            }
        };
        
        setTimeout(() => {
            if (!foundIp) reject();
        }, 1000);
    });
}

// Browser Info
function getBrowserInfo() {
    const userAgent = navigator.userAgent;
    if (userAgent.includes('Chrome')) return 'Chrome';
    if (userAgent.includes('Firefox')) return 'Firefox';
    if (userAgent.includes('Safari')) return 'Safari';
    if (userAgent.includes('Edge')) return 'Edge';
    return 'Unbekannt';
}

// Port Scanner
function scanPorts() {
    const startPort = parseInt(document.getElementById('portStart').value);
    const endPort = parseInt(document.getElementById('portEnd').value);
    const resultsDiv = document.getElementById('portResults');
    
    if (isNaN(startPort) || isNaN(endPort)) {
        resultsDiv.innerHTML = '<p>Bitte geben Sie gÃ¼ltige Port-Nummern ein!</p>';
        return;
    }
    
    if (startPort > endPort) {
        resultsDiv.innerHTML = '<p>Start-Port muss kleiner als End-Port sein!</p>';
        return;
    }
    
    resultsDiv.innerHTML = '<p>Scanne Ports ' + startPort + ' - ' + endPort + '...</p>';
    
    const ports = [];
    let completed = 0;
    
    for (let port = startPort; port <= endPort; port++) {
        ports.push(port);
    }
    
    resultsDiv.innerHTML = '';
    
    ports.forEach(port => {
        testPort('localhost', port).then(isOpen => {
            completed++;
            const status = isOpen ? 
                `<span class="port-open">Port ${port}: OFFEN âœ“</span>` : 
                `<span class="port-closed">Port ${port}: GESCHLOSSEN</span>`;
            resultsDiv.innerHTML += '<p>' + status + '</p>';
            
            // Fortschritt anzeigen
            const progress = Math.round((completed / ports.length) * 100);
            document.title = `Scanning ${progress}%`;
            
            if (completed === ports.length) {
                document.title = 'Notizen Logbuch & IP Scanner';
                resultsDiv.innerHTML += '<p><strong>Scan abgeschlossen!</strong></p>';
            }
        });
    });
}

// Port testen
function testPort(host, port) {
    return new Promise((resolve) => {
        const socket = new XMLHttpRequest();
        socket.timeout = 500;
        
        socket.onload = () => resolve(true);
        socket.onerror = () => resolve(false);
        socket.ontimeout = () => resolve(false);
        
        try {
            socket.open('GET', `http://${host}:${port}`, true);
            socket.send();
        } catch (e) {
            resolve(false);
        }
    });
}

// Netzwerk Scan (simuliert)
function scanNetwork() {
    const resultsDiv = document.getElementById('deviceResults');
    resultsDiv.innerHTML = '<p>Scanne lokales Netzwerk...</p>';
    
    // WebRTC nutzen um lokale IP zu bekommen
    getLocalIP().then(myIp => {
        const octets = myIp.split('.');
        octets[3] = '0';
        const networkPrefix = octets.join('.');
        
        resultsDiv.innerHTML = '';
        let found = 0;
        
        // Scanne gÃ¤ngige GerÃ¤te im lokalen Netzwerk
        const commonIps = [
            1, 2, 254, 255, // Gateway, Router
            100, 101, 102, 103, // Drucker, GerÃ¤te
            200, 201, 202, 203  // Weitere GerÃ¤te
        ];
        
        commonIps.forEach(ip => {
            const testIp = octets.slice(0, 3).join('.') + '.' + ip;
            testDeviceAvailable(testIp).then(isAvailable => {
                if (isAvailable) {
                    found++;
                    const deviceHtml = `<div class="device-item">
                        <strong>ðŸ–¥ï¸ GerÃ¤t gefunden:</strong> ${testIp}
                    </div>`;
                    resultsDiv.innerHTML += deviceHtml;
                }
                
                if (found === 0 && commonIps.indexOf(ip) === commonIps.length - 1) {
                    resultsDiv.innerHTML += '<p>Keine zusÃ¤tzlichen GerÃ¤te gefunden.</p>';
                }
            });
        });
        
        resultsDiv.innerHTML += '<p>Scan wird durchgefÃ¼hrt...</p>';
    }).catch(() => {
        resultsDiv.innerHTML = '<p>Netzwerk-Scan nicht verfÃ¼gbar. Lokale IP konnte nicht ermittelt werden.</p>';
    });
}

// GerÃ¤t verfÃ¼gbarkeit testen
function testDeviceAvailable(ip) {
    return new Promise((resolve) => {
        const xhr = new XMLHttpRequest();
        xhr.timeout = 300;
        
        xhr.onload = () => resolve(true);
        xhr.onerror = () => resolve(false);
        xhr.ontimeout = () => resolve(false);
        
        try {
            xhr.open('GET', `http://${ip}:80/`, true);
            xhr.send();
        } catch (e) {
            resolve(false);
        }
    });
}
