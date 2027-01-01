    def _delete_user_frame(self, frame_id):
        # Assuming the library is accessible via self.user_library or similar
        # Access the component object to get its display name
        component = self.user_library.get(frame_id)
        name = component.name if component else frame_id
        
        reply = QMessageBox.question(
            self, 'Delete Component',
            f"Are you sure you want to delete the component '{name}'?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )

        if reply == QMessageBox.Yes:
            self.user_library.remove(frame_id)
            self.update_library_ui()