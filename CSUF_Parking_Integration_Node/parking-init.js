// Load once after the existing parking cards and configuration script.
window.parkingAvailability = CampusParking.start({ endpoint: window.PARKING_API_URL });
